"""Jev (TypeSafe AI System One) — HTTP client and question/answer shapes.

Jev is a fast, cheap AI model that returns typed, calibrated probabilities
instead of generated text. Three primitives in one call:

- noul   — yes/no probability in [0..1]
- choice — pick one of up to 255 options, with full distribution
- score  — weighted value across 2..10 ordered levels

The whole point of integrating Jev into gameplan: replace
`do_classify_change`-style "ask an LLM, regex-parse VERDICT:" with a
calibrated probability the runner can route on directly. ~70-500ms
latency, $0.042/MTok input (output is free). No subprocess; pure HTTP
over stdlib `urllib.request` per the project's stdlib-only-when-
reasonable convention.

Auth: bearer token from TYPESAFE_API_KEY (env). Endpoints:
- POST /v1/systemone  → evaluate(state, questions, model)

Error model:
- 401 → JevAuthError        (no retry — bad key)
- 422 → JevValidationError  (no retry — caller bug)
- 429 → JevRateLimitError   (retry with backoff: 1s, 2s, 4s)
- 5xx → JevServerError      (retry with backoff: 1s, 2s, 4s)
- other → JevError

Question/answer dataclasses are deliberately small and explicit.
They're the on-wire contract for the step layer; keep them in sync
with the TypeSafe AI API surface, not with gameplan's internal
vocabulary.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Optional, Union

# Pricing: input tokens $0.042 / 1M; output tokens are free.
JEV_INPUT_COST_PER_TOKEN_USD: float = 0.042 / 1_000_000.0

# Default base URL for the TypeSafe AI API. Configurable for tests
# (mocking urlopen doesn't need it, but a staging harness might).
DEFAULT_BASE_URL: str = "https://api.typesafe.ai"

# Retry backoff schedule (seconds) for 429 / 529.
_RETRY_BACKOFFS: tuple[float, ...] = (1.0, 2.0, 4.0)

# Network timeout (seconds) per attempt.
_DEFAULT_TIMEOUT: float = 30.0


# ---------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------


class JevError(Exception):
    """Base exception for all Jev HTTP / response failures.

    Carries `status_code` (HTTP status or None for transport errors)
    and `body` (the parsed JSON body if the server returned one,
    else the raw text). Subclasses are raised for specific status
    codes so callers can branch without inspecting strings.
    """

    status_code: Optional[int]
    body: Any

    def __init__(
        self, message: str, *, status_code: Optional[int] = None, body: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class JevAuthError(JevError):
    """401 — bad or missing API key. Do not retry."""


class JevValidationError(JevError):
    """422 — request payload is invalid. Do not retry (caller bug)."""


class JevRateLimitError(JevError):
    """429 — rate-limited. Retry with exponential backoff."""


class JevServerError(JevError):
    """5xx — server overload or outage. Retry with backoff."""


# ---------------------------------------------------------------------
# Question builders (client → server)
# ---------------------------------------------------------------------


def build_noul(
    instructions: str,
    *,
    criteria_true: Optional[str] = None,
    criteria_false: Optional[str] = None,
) -> dict[str, Any]:
    """Build a noul (yes/no probability) question.

    `instructions` is the prompt sent to Jev. `criteria_true` /
    `criteria_false` (optional) are short descriptions of what "true"
    and "false" mean for this question — they sharpen the
    probability when the instructions alone are ambiguous. Omit
    them when the instructions are self-explanatory.

    On the wire, noul uses `criteria` as a nested object:
        "criteria": {"true": "...", "false": "..."}
    per https://docs.typesafe.ai/api#noul. Both this nested form
    AND the flat `criteria_true`/`criteria_false` form are accepted
    by the API (verified 2026-09-22), but the nested form matches
    the docs and matches the choice/score `criteria` convention.
    """
    q: dict[str, Any] = {"type": "noul", "instructions": instructions}
    if criteria_true is not None or criteria_false is not None:
        crit: dict[str, Any] = {}
        if criteria_true is not None:
            crit["true"] = criteria_true
        if criteria_false is not None:
            crit["false"] = criteria_false
        q["criteria"] = crit
    return q


def build_choice(
    instructions: str, criteria: dict[str, Optional[str]],
) -> dict[str, Any]:
    """Build a choice (1-of-N) question.

    `criteria` maps each option id → its description (or None if no
    description is needed). Up to 255 options. The chosen option's id
    becomes the routing string the DAG can branch on.
    """
    if not criteria:
        raise ValueError("choice question requires at least one option")
    if len(criteria) > 255:
        raise ValueError("choice question supports at most 255 options")
    return {
        "type": "choice",
        "instructions": instructions,
        "criteria": dict(criteria),
    }


def build_score(
    instructions: str,
    levels: list[str],
    *,
    criteria: list[str] | None = None,
) -> dict[str, Any]:
    """Build a score (weighted value across ordered levels) question.

    Args:
        instructions: What the model should rate.
        levels: Ordered levels from low to high; 2..10 of them.
            The Jev API calls this field `criteria` on the wire —
            we accept `levels` as the Python kwarg because it matches
            the step's state key (state.jev_levels) and reads more
            naturally; we translate to `criteria` below.
        criteria: Optional explicit override of the wire field.
            If provided, used instead of `levels`. Useful for tests
            that need to mirror the upstream API contract verbatim.

    Jev returns a weighted score in [0..N] plus the full probability
    distribution across the levels (keys are stringified indices
    like "0", "1", "2" — see the docs API reference for score).
    """
    wire_levels = criteria if criteria is not None else levels
    if len(wire_levels) < 2:
        raise ValueError("score question requires at least 2 levels")
    if len(wire_levels) > 10:
        raise ValueError("score question supports at most 10 levels")
    return {
        "type": "score",
        "instructions": instructions,
        # API contract: score question uses `criteria`, not `levels`.
        # See https://docs.typesafe.ai/api#score.
        "criteria": list(wire_levels),
    }


# ---------------------------------------------------------------------
# Answer parsing (server → client)
# ---------------------------------------------------------------------


@dataclass
class NoulAnswer:
    """Calibrated yes/no probability in [0..1]."""

    noul: float
    confidence: float = 0.0

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "NoulAnswer":
        """Parse a raw API answer dict into a NoulAnswer.

        Convenience constructor — equivalent to
        `parse_answer("noul", raw)` for the noul case but doesn't
        require the question_type argument when you already know it.
        """
        if not isinstance(raw, dict):
            raise JevError(
                f"noul answer must be a dict, got {type(raw).__name__}"
            )
        noul = raw.get("noul")
        if noul is None:
            raise JevError("noul answer missing 'noul' field")
        return cls(
            noul=float(noul),
            confidence=float(raw.get("confidence", 0.0) or 0.0),
        )

    def as_bool(self, threshold: float = 0.5) -> bool:
        """Map the noul to a boolean via `threshold`. Pure convenience
        for callers that want a boolean; the noul itself is the
        calibrated signal — branches on threshold when possible."""
        if not 0.0 <= threshold <= 1.0:
            raise ValueError(f"threshold must be in [0,1], got {threshold}")
        return self.noul >= threshold


@dataclass
class ChoiceAnswer:
    """One option picked from a choice question."""

    choice: str
    probabilities: dict[str, float] = field(default_factory=dict)
    confidence: float = 0.0

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "ChoiceAnswer":
        """Parse a raw API answer dict into a ChoiceAnswer."""
        if not isinstance(raw, dict):
            raise JevError(
                f"choice answer must be a dict, got {type(raw).__name__}"
            )
        choice = raw.get("choice")
        if not choice:
            raise JevError("choice answer missing 'choice' field")
        return cls(
            choice=str(choice),
            probabilities=dict(raw.get("probabilities") or {}),
            confidence=float(raw.get("confidence", 0.0) or 0.0),
        )


@dataclass
class ScoreAnswer:
    """Weighted score across ordered levels."""

    score: float
    legend: dict[str, str] = field(default_factory=dict)
    probabilities: dict[str, float] = field(default_factory=dict)
    confidence: float = 0.0

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "ScoreAnswer":
        """Parse a raw API answer dict into a ScoreAnswer."""
        if not isinstance(raw, dict):
            raise JevError(
                f"score answer must be a dict, got {type(raw).__name__}"
            )
        score = raw.get("score")
        if score is None:
            raise JevError("score answer missing 'score' field")
        return cls(
            score=float(score),
            legend=dict(raw.get("legend") or {}),
            probabilities=dict(raw.get("probabilities") or {}),
            confidence=float(raw.get("confidence", 0.0) or 0.0),
        )


def parse_answer(question_type: str, raw: dict[str, Any]) -> Any:
    """Parse one answer from the API response into a typed object.

    `question_type` must match the question that was asked. The
    returned object exposes the calibrated signal plus confidence;
    it does NOT invent routing outcomes — that's the step layer's
    job.
    """
    if not isinstance(raw, dict):
        raise JevError(f"answer must be a dict, got {type(raw).__name__}")
    confidence = float(raw.get("confidence", 0.0) or 0.0)
    if question_type == "noul":
        noul = raw.get("noul")
        if noul is None:
            raise JevError("noul answer missing 'noul' field")
        return NoulAnswer(noul=float(noul), confidence=confidence)
    if question_type == "choice":
        choice = raw.get("choice")
        if not choice:
            raise JevError("choice answer missing 'choice' field")
        probs = raw.get("probabilities") or {}
        return ChoiceAnswer(
            choice=str(choice),
            probabilities=dict(probs),
            confidence=confidence,
        )
    if question_type == "score":
        score = raw.get("score")
        if score is None:
            raise JevError("score answer missing 'score' field")
        return ScoreAnswer(
            score=float(score),
            legend=dict(raw.get("legend") or {}),
            probabilities=dict(raw.get("probabilities") or {}),
            confidence=confidence,
        )
    raise JevError(f"unknown question type: {question_type!r}")


# ---------------------------------------------------------------------
# HTTP client
# ---------------------------------------------------------------------


class JevClient:
    """Synchronous HTTP client for the TypeSafe AI Jev API.

    Construct with an API key (use `JevClient.from_env()` to read
    TYPESAFE_API_KEY from os.environ). `evaluate()` is the only
    public call; it handles auth, JSON encoding, retries on 429/5xx,
    and raises typed exceptions on failure.

    Retries use exponential backoff (1s, 2s, 4s by default). 422
    validation errors are raised immediately (caller bug — no point
    retrying). 401 auth errors are raised immediately too.
    """

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = _DEFAULT_TIMEOUT,
        retries: int = 3,
    ) -> None:
        if not api_key:
            raise ValueError("api_key is required (use TYPESAFE_API_KEY env)")
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = float(timeout)
        # `retries` is the count of attempts AFTER the first; total
        # tries = retries + 1. Match the brief: 3 retries means up
        # to 4 HTTP attempts (1, 2, 3, 4).
        self._retries = max(0, int(retries))

    @classmethod
    def from_env(
        cls,
        *,
        env_var: str = "TYPESAFE_API_KEY",
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = _DEFAULT_TIMEOUT,
        retries: int = 3,
    ) -> "JevClient":
        """Build a client from `env_var` (default TYPESAFE_API_KEY).

        Raises ValueError with a clear message when the env var is
        unset or empty. Used by the step layer — never reach into
        os.environ directly from a step.
        """
        import os

        key = os.environ.get(env_var, "").strip()
        if not key:
            raise ValueError(
                f"{env_var} is not set — add it to ~/.gameplan/.env.secrets "
                f"or export it before running gameplan"
            )
        return cls(
            key,
            base_url=base_url,
            timeout=timeout,
            retries=retries,
        )

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def timeout(self) -> float:
        return self._timeout

    @property
    def retries(self) -> int:
        return self._retries

    def evaluate(
        self,
        state: Union[str, dict, list],
        questions: dict[str, dict[str, Any]],
        *,
        model: str = "jev-latest",
    ) -> dict[str, Any]:
        """Call /v1/systemone with `state` + `questions`, return parsed JSON.

        `state` is the input Jev evaluates (free-form: string, dict,
        or list — Jev handles each). `questions` maps question id →
        question spec (use `build_noul` / `build_choice` / `build_score`
        to construct). `model` defaults to "jev-latest" (the rolling
        pinned build); versioned IDs like "jev-1.13.0" are also
        accepted by the API.

        On HTTP failure raises a `JevError` subclass. The raw response
        body is attached for diagnostics; the returned dict on
        success is the full {model, answers, usage} envelope.
        """
        if not questions:
            raise ValueError("questions must be a non-empty dict of question specs")
        payload = {
            "state": state,
            "model": model,
            "questions": questions,
        }
        url = f"{self._base_url}/v1/systemone"
        return self._request_json(url, payload)

    # ----- internal: HTTP + retry loop -----

    def _request_json(
        self, url: str, payload: dict[str, Any],
    ) -> dict[str, Any]:
        """POST `payload` to `url` with bearer auth, parse JSON.

        Retries on 429 (rate limit) and 5xx (server) with the
        exponential backoff schedule. No retry on 401 (auth) or
        422 (validation). Network errors (URLError, TimeoutError)
        propagate as JevError with status_code=None.
        """
        body = json.dumps(payload).encode("utf-8")
        last_exc: Optional[JevError] = None
        # attempts = self._retries + 1 (initial + retries)
        for attempt in range(self._retries + 1):
            req = urllib.request.Request(
                url,
                data=body,
                method="POST",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "User-Agent": "gameplan-jev/1.0",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                    raw = resp.read()
                data = json.loads(raw.decode("utf-8"))
                if not isinstance(data, dict):
                    raise JevError(
                        "Jev returned a non-object JSON response",
                        status_code=getattr(resp, "status", None),
                        body=data,
                    )
                return data
            except urllib.error.HTTPError as e:
                # Read the body for the error message (small in practice).
                try:
                    err_raw = e.read()
                except Exception:  # noqa: BLE001 — best-effort body read
                    err_raw = b""
                err_body: Any
                try:
                    err_body = json.loads(err_raw.decode("utf-8")) if err_raw else None
                except Exception:  # noqa: BLE001 — not JSON; keep raw text
                    err_body = err_raw.decode("utf-8", errors="replace") or None
                mapped = _map_http_error(e.code, err_body)
                # Retryable status: 429 (rate limit), 529 (overload),
                # other 5xx. The brief pins backoff on 429/529; treat
                # any 5xx the same way — it's the same failure shape
                # from the caller's perspective.
                if _is_retryable_status(e.code) and attempt < self._retries:
                    delay = _RETRY_BACKOFFS[min(attempt, len(_RETRY_BACKOFFS) - 1)]
                    time.sleep(delay)
                    last_exc = mapped
                    continue
                raise mapped from None
            except urllib.error.URLError as e:
                # Network-level failure (DNS, connection refused, etc).
                # Don't retry — usually a config bug, not transient.
                raise JevError(
                    f"Jev network error: {e.reason}",
                    status_code=None,
                    body=str(e.reason),
                ) from e
            except (TimeoutError, OSError) as e:
                raise JevError(
                    f"Jev transport error: {e}",
                    status_code=None,
                    body=str(e),
                ) from e
        # Should be unreachable — the loop either returns or raises.
        assert last_exc is not None
        raise last_exc


# ---------------------------------------------------------------------
# HTTP helpers (module-private; pure functions for testability)
# ---------------------------------------------------------------------


def _is_retryable_status(status: Optional[int]) -> bool:
    """429 (rate limit) and 5xx (server) are retryable.

    529 is the API's documented overload signal; treat it like any
    other 5xx.
    """
    if status is None:
        return False
    if status == 429:
        return True
    return 500 <= status < 600


def _map_http_error(status: int, body: Any) -> JevError:
    """Map an HTTP status + body to a typed JevError subclass.

    Order matters: 429 is more specific than the 5xx range check,
    and 422 is more specific than the generic 4xx. Defaults to
    JevError for unmapped codes.
    """
    msg = _format_error_message(status, body)
    if status == 401:
        return JevAuthError(msg, status_code=401, body=body)
    if status == 422:
        return JevValidationError(msg, status_code=422, body=body)
    if status == 429:
        return JevRateLimitError(msg, status_code=429, body=body)
    if 500 <= status < 600:
        return JevServerError(msg, status_code=status, body=body)
    return JevError(msg, status_code=status, body=body)


def _format_error_message(status: int, body: Any) -> str:
    """Best-effort error message from the response body.

    Some error bodies are `{"error": "..."}`; others are
    `{"detail": [...]}`. We don't over-fit — just surface what
    the server told us.
    """
    if isinstance(body, dict):
        for key in ("error", "message", "detail"):
            val = body.get(key)
            if isinstance(val, str) and val:
                return f"Jev HTTP {status}: {val}"
            if val is not None:
                return f"Jev HTTP {status}: {val!r}"
    if isinstance(body, str) and body:
        return f"Jev HTTP {status}: {body}"
    return f"Jev HTTP {status}"