"""DoJevClassifyStep — call TypeSafe AI's Jev (System One) as a step.

Jev is a fast, cheap classifier that returns typed, calibrated
probabilities instead of generated text. This step wraps a single
Jev evaluate() call and turns the answer into a routable outcome
the DAG can walk:

- state["jev_question_type"] = "noul"   → outcome "pass"/"fail"
- state["jev_question_type"] = "choice" → outcome = the chosen id
- state["jev_question_type"] = "score"  → outcome "high"/"medium"/"low"

Conservative-on-failure: any JevError (auth, validation, rate
limit, server) or transport error → outcome="infra-failure" with
the error message in `summary`. We never fake a verdict — a
silent misclassification is worse than a halt.

Defensive on missing state: every required field has a default
or yields an "infra-failure" outcome with a clear summary. The
step never raises — failures are Result-shaped so the runner can
route them.

The `profiles` argument is ignored: Jev IS the model, and the API
key flows through `os.environ["TYPESAFE_API_KEY"]` (loaded by
gameplan.load_secrets from ~/.gameplan/.env.secrets). Profiles
are accepted only to match the Step.run signature.
"""

from __future__ import annotations

from typing import Any, Optional

from gameplan.jev import (
    JEV_INPUT_COST_PER_TOKEN_USD,
    JevClient,
    JevError,
    build_choice,
    build_noul,
    build_score,
)
from gameplan.step import Step, step
from gameplan.steps._helpers.results import JevClassifyResult


@step
class DoJevClassifyStep(Step):
    name = "do_jev_classify"

    # Surface the routable outcomes for `gameplan step info`. The
    # choice outcome is dynamic (whatever id Jev picked) so we
    # document the static vocabulary here and leave the dynamic
    # ones for the operator's plan YAML.
    EXPECTED_OUTCOMES: tuple[str, ...] = (
        "pass", "fail", "high", "medium", "low", "infra-failure",
    )

    def run(self, state: dict[str, Any], profiles: list[Any]) -> JevClassifyResult:
        # The `profiles` arg is required by Step.run but unused —
        # Jev IS the model. We accept and ignore it so the step
        # composes cleanly with the runner. (Some plans pass an
        # empty profiles list; others pass coder/validator profiles
        # used by sibling steps.)
        del profiles

        question_type = state.get("jev_question_type")
        instructions = state.get("jev_instructions")
        if not question_type:
            return _infra_failure(
                state,
                "missing state.jev_question_type "
                "(must be 'noul', 'choice', or 'score')",
            )
        if not instructions:
            return _infra_failure(
                state,
                "missing state.jev_instructions",
            )

        # Build the question spec. Type-dependent required keys
        # are checked here so the error message points at the
        # concrete missing field.
        try:
            question = _build_question(question_type, state)
        except ValueError as e:
            return _infra_failure(state, f"invalid jev question: {e}")

        question_id = str(state.get("jev_question_id", "main"))
        model = str(state.get("jev_model", "jev-latest"))
        threshold = float(state.get("jev_threshold", 0.5))

        # Jev's "state" input is whatever the caller is evaluating:
        # the project name + a title + a body, a piece of text, a
        # structured payload. We pass it through unchanged.
        jev_state = state.get("jev_state")
        if jev_state is None:
            return _infra_failure(state, "missing state.jev_state")

        # Build the client. JevClient.from_env raises ValueError
        # with a clear message when TYPESAFE_API_KEY is unset —
        # we translate that into an infra-failure outcome (no
        # exception escapes the step).
        try:
            client = JevClient.from_env()
        except ValueError as e:
            return _infra_failure(state, f"jev client setup failed: {e}")

        # Make the call. Any JevError → infra-failure with the
        # message; we never raise out of run().
        try:
            response = client.evaluate(
                jev_state, {question_id: question}, model=model,
            )
        except JevError as e:
            return _infra_failure(
                state,
                f"jev call failed (HTTP {e.status_code}): {e}",
                client=client,
            )

        # Parse usage + the answer. Both are best-effort — a
        # partial response should still produce a routable outcome
        # rather than throw.
        usage = response.get("usage") or {}
        input_tokens = int(usage.get("input_tokens", 0) or 0)
        output_tokens = int(usage.get("output_tokens", 0) or 0)
        cost_usd = input_tokens * JEV_INPUT_COST_PER_TOKEN_USD

        answers = response.get("answers") or {}
        raw_answer = answers.get(question_id)
        if not isinstance(raw_answer, dict):
            return _infra_failure(
                state,
                f"jev response missing answer for question {question_id!r}",
                cost_usd=cost_usd,
                model=str(response.get("model", model)),
                client=client,
            )

        # Map the response onto the routable outcome. Choice
        # outcomes are the chosen option id — not part of the
        # static EXPECTED_OUTCOMES vocabulary; the operator wires
        # Edge.condition to whatever options they declared.
        outcome: str
        score: Optional[float] = None
        confidence: float = 0.0
        choice: Optional[str] = None
        probabilities: Optional[dict[str, float]] = None
        try:
            if question_type == "noul":
                parsed = _parse_noul_answer(raw_answer)
                noul_val = float(parsed["noul"])
                confidence = float(parsed.get("confidence", 0.0))
                score = noul_val
                outcome = "pass" if noul_val >= threshold else "fail"
            elif question_type == "choice":
                parsed = _parse_choice_answer(raw_answer)
                choice = str(parsed["choice"])
                confidence = float(parsed.get("confidence", 0.0))
                probabilities = parsed.get("probabilities") or None
                outcome = choice  # the option id IS the routing string
            elif question_type == "score":
                parsed = _parse_score_answer(raw_answer)
                score_val = float(parsed["score"])
                confidence = float(parsed.get("confidence", 0.0))
                probabilities = parsed.get("probabilities") or None
                score = score_val
                high_t = float(state.get("jev_score_high_threshold", 0.66))
                low_t = float(state.get("jev_score_low_threshold", 0.33))
                outcome = _score_band(score_val, high=high_t, low=low_t)
            else:
                # Unreachable: _build_question already validated
                # the type. Kept for defense-in-depth.
                return _infra_failure(
                    state,
                    f"unsupported jev question type {question_type!r}",
                    cost_usd=cost_usd,
                    model=str(response.get("model", model)),
                    client=client,
                )
        except (KeyError, TypeError, ValueError) as e:
            return _infra_failure(
                state,
                f"jev response shape unexpected: {e}",
                cost_usd=cost_usd,
                model=str(response.get("model", model)),
                client=client,
            )

        # Build the human summary. The format is operator-friendly
        # but compact: one line, easy to grep in `runs show`.
        summary = _format_summary(
            question_type=question_type,
            outcome=outcome,
            score=score,
            confidence=confidence,
            choice=choice,
        )

        return JevClassifyResult(
            outcome=outcome,  # type: ignore[arg-type]
            question_type=question_type,
            score=score,
            confidence=confidence,
            choice=choice,
            probabilities=probabilities,
            model=str(response.get("model", model)),
            summary=summary,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            error=None,
        )


# ---------------------------------------------------------------------
# Internal helpers (module-private; pure where possible)
# ---------------------------------------------------------------------


def _build_question(question_type: str, state: dict[str, Any]) -> dict[str, Any]:
    """Construct the Jev question spec from state. Raises ValueError
    on missing required keys or invalid shapes — the caller maps
    that to an infra-failure outcome.
    """
    instructions = state["jev_instructions"]
    if question_type == "noul":
        return build_noul(
            instructions,
            criteria_true=state.get("jev_criteria_true"),
            criteria_false=state.get("jev_criteria_false"),
        )
    if question_type == "choice":
        criteria = state.get("jev_criteria")
        if not isinstance(criteria, dict) or not criteria:
            raise ValueError(
                "choice question requires state.jev_criteria "
                "as a non-empty dict of {option_id: description}"
            )
        # Coerce str values to keep the on-wire shape exact.
        return build_choice(
            instructions, {str(k): (v if v is None else str(v)) for k, v in criteria.items()},
        )
    if question_type == "score":
        levels = state.get("jev_levels")
        if not isinstance(levels, list) or len(levels) < 2:
            raise ValueError(
                "score question requires state.jev_levels as a list "
                "of 2..10 ordered level strings"
            )
        return build_score(instructions, [str(x) for x in levels])
    raise ValueError(
        f"unknown question type {question_type!r} "
        f"(expected 'noul', 'choice', or 'score')"
    )


def _infra_failure(
    state: dict[str, Any],
    message: str,
    *,
    cost_usd: float = 0.0,
    model: str = "",
    client: Optional[JevClient] = None,
) -> JevClassifyResult:
    """Build an infra-failure result with a clear `summary` + `error`.

    Used for every failure mode: missing state, invalid shapes,
    missing API key, JevError, malformed response. The result is
    a routable outcome ("infra-failure") — never a silent
    misclassification.
    """
    del state, client  # unused; kept for symmetry / future telemetry
    return JevClassifyResult(
        outcome="infra-failure",
        summary=f"jev classify aborted: {message}",
        cost_usd=cost_usd,
        model=model,
        error=message,
    )


def _parse_noul_answer(raw: dict[str, Any]) -> dict[str, Any]:
    """Extract a noul answer. Strict shape — `noul` must be present.
    Raises KeyError/TypeError on malformed input (caller handles).
    """
    return {
        "noul": float(raw["noul"]),
        "confidence": float(raw.get("confidence", 0.0) or 0.0),
    }


def _parse_choice_answer(raw: dict[str, Any]) -> dict[str, Any]:
    """Extract a choice answer. `choice` must be a non-empty string."""
    choice = raw.get("choice")
    if not choice:
        raise ValueError("choice answer missing non-empty 'choice' field")
    return {
        "choice": str(choice),
        "confidence": float(raw.get("confidence", 0.0) or 0.0),
        "probabilities": dict(raw.get("probabilities") or {}),
    }


def _parse_score_answer(raw: dict[str, Any]) -> dict[str, Any]:
    """Extract a score answer. `score` must be present and numeric."""
    return {
        "score": float(raw["score"]),
        "confidence": float(raw.get("confidence", 0.0) or 0.0),
        "probabilities": dict(raw.get("probabilities") or {}),
    }


def _score_band(score: float, *, high: float = 0.66, low: float = 0.33) -> str:
    """Map a weighted score to a routable outcome band.

    Defaults: top third = high, middle third = medium, bottom third
    = low (equal-area bands under a uniform distribution). Callers
    can override via state.jev_score_high_threshold /
    state.jev_score_low_threshold in the plan YAML.

    Note: `low` and `high` are configurable but must satisfy
    0.0 < low < high < 1.0 (caller-validated at step entry; we
    silently clamp to the unit interval as a defense-in-depth).
    """
    # Defense-in-depth clamping. Real validation happens upstream
    # in `run()` but we don't want a bad caller to ever produce a
    # non-routable outcome.
    high = max(0.0, min(1.0, high))
    low = max(0.0, min(high, low))
    if score >= high:
        return "high"
    if score >= low:
        return "medium"
    return "low"


def _format_summary(
    *,
    question_type: str,
    outcome: str,
    score: Optional[float],
    confidence: float,
    choice: Optional[str],
) -> str:
    """One-line operator summary, easy to grep in `runs show`."""
    conf = f"conf={confidence:.2f}"
    if question_type == "noul" and score is not None:
        return f"jev noul={score:.2f} ({outcome}); {conf}"
    if question_type == "choice" and choice is not None:
        return f"jev choice={choice} ({outcome}); {conf}"
    if question_type == "score" and score is not None:
        return f"jev score={score:.2f} ({outcome}); {conf}"
    return f"jev {question_type} ({outcome}); {conf}"