"""DoAttemptFixStep — run one coder to attempt the fix.

Pure verb: pick a profile (default first in profiles list), render
the prompt, invoke hermes, parse outcome, return AttemptFixResult.

NO retry/scaffold/telemetry logic in this body — see retry.py,
the multi-model scaffold step (deferred to v2 per epic #11), and
telemetry.py for those concerns.

The runner applies RetryPolicy for this step; the prompt template
is responsible for the model producing an OUTCOME line.

MoA scaffolding (per epic #5 AC #3, change `do-attempt-fix-moa`):
when multiple profiles are configured, iterate through them in
order. On outcomes that the runner considers retryable (parse_miss,
infra-failure), fall through to the next profile. On non-retryable
outcomes (success, cannot-fix, needs-human, discovered-on-main,
rejected), return immediately. Records which profile produced the
final result in AttemptFixResult.profile_used.
"""

from __future__ import annotations

from typing import Any

from gameplan.step import Step, step
from gameplan.steps._helpers.results import AttemptFixResult


# Mapping table for hermes-parsed outcomes -> step-outcome vocabulary.
# Pin per OpenSpec change `outcome-gate`. The hermes parser returns raw
# strings (e.g. "fixed", "already-fixed"); the runner expects the
# step-result vocabulary. The runner's retry policy keys off these
# names — e.g. `infra-failure` retries; `cannot-fix` does NOT retry.
_HERMES_TO_STEP_OUTCOME: dict[str, str] = {
    "fixed":          "success",
    "already-fixed":  "discovered-on-main",
    "cannot-fix":     "cannot-fix",
    "needs-human":    "needs-human",
    "needs_human":    "needs-human",
    "infra-failure":  "infra-failure",
    "rejected":       "rejected",  # not in this step's vocab, but pass through
    "parse_miss":     "parse_miss",  # MoA fallback signal
}


# Outcomes that warrant trying the next profile in a multi-profile
# MoA run. These are signals of "this attempt failed to produce a
# usable result" — not "this model is finished".
# See OpenSpec change `do-attempt-fix-moa`.
_MOA_FALLTHROUGH_OUTCOMES = frozenset({"parse_miss", "infra-failure"})


def _map_outcome(hermes_outcome: str) -> str:
    """Normalize a hermes outcome string into the step-result vocabulary.

    Unknown values pass through unchanged so future hermes outcomes
    don't silently disappear.
    """
    return _HERMES_TO_STEP_OUTCOME.get(hermes_outcome, hermes_outcome)


def _render_prompt(profile: Any, state: dict[str, Any]) -> str:
    """Build the prompt-render state from a step state and a profile."""
    return profile.render_prompt({
        "repo": state.get("project", ""),
        "issue_number": state.get("ticket_id", ""),
        "expected_branch": state.get("expected_branch") or state.get("branch") or "",
        "issue": {
            "title": state.get("title", ""),
            "body": state.get("body", ""),
            "labels": state.get("labels", []),
        },
        "branch": state.get("branch"),
        "previous_failure": state.get("previous_failure_summary", ""),
    })


def _capture_diff(cwd: Any, branch: str, max_chars: int = 8000) -> str:
    """Capture the unified diff for a branch vs origin/main.

    Truncates to max_chars with a "[truncated]" marker. Returns ""
    if the diff is empty (e.g. already-fixed / no commits ahead of main).
    """
    from gameplan.branch import get_branch_diff
    if not cwd:
        return ""
    diff = get_branch_diff(cwd, branch) or ""
    if not diff:
        return ""
    if len(diff) > max_chars:
        return diff[:max_chars] + "\n[truncated]"
    return diff


def _attempt_one(profile: Any, state: dict[str, Any]) -> AttemptFixResult:
    """Run hermes chat with one profile and return the AttemptFixResult.

    Does NOT consider MoA fallback. Use run() for that.
    """
    from gameplan.hermes import run_hermes_chat
    prompt = _render_prompt(profile, state)
    # The plan, when the issue was planned: fetch_issue rendered the
    # openspec change into state. Appended AFTER the template so it
    # works with every existing profile template unchanged.
    openspec_context = state.get("openspec_context", "")
    if openspec_context:
        prompt = f"{prompt}\n\n{openspec_context}"
    # Reframe guidance after a validation rejection: the pipeline
    # is telling the next attempt what to do DIFFERENTLY.
    reframe = state.get("reframe_guidance", "")
    if reframe:
        prompt = (
            f"{prompt}\n\n## Reframe — a previous attempt was "
            f"rejected. Follow this new approach:\n{reframe}"
        )
    result = run_hermes_chat(
        profile=profile,
        user_prompt=prompt,
        cwd=state.get("worktree_path"),
        timeout=int(state.get("step_timeout", 900)),
    )
    step_outcome = _map_outcome(result.outcome)
    # Capture the diff after a successful attempt. Skip for
    # already-fixed (no diff possible — the branch is at parity
    # with origin/main) and when no worktree is available.
    diff = ""
    if step_outcome == "discovered-on-main":
        pass  # empty diff, is_on_main=True
    elif state.get("worktree_path"):
        diff = _capture_diff(state["worktree_path"], result.branch or "")
    return AttemptFixResult(
        outcome=step_outcome,
        summary=result.summary,
        branch=result.branch or "",
        is_on_main=(step_outcome == "discovered-on-main"),
        cost_usd=result.cost_usd,
        raw_output=result.raw_output,
        profile_name=getattr(profile, "name", ""),
        model=getattr(profile, "model_id", ""),
        diff=diff,
    )


@step
class DoAttemptFixStep(Step):
    name = "do_attempt_fix"
    # Issue #103: surface the OUTCOME contract so `gameplan step
    # info` can render it for the operator. These are the strings
    # the coder profile is asked to emit (after _map_outcome
    # normalization); the validator maps them to the runner
    # vocabulary (success, cannot-fix, needs-human, etc.).
    EXPECTED_OUTCOMES = ("fixed", "already-fixed", "cannot-fix",
                         "needs-human", "infra-failure", "parse_miss")

    def run(self, state: dict[str, Any], profiles: list[Any]) -> AttemptFixResult:
        if not profiles:
            return AttemptFixResult(
                outcome="cannot-fix",
                summary="no profiles configured",
                profile_name="",
            )

        # Single-profile case: backward-compatible behavior.
        if len(profiles) == 1:
            return _attempt_one(profiles[0], state)

        # MoA scaffolding: sequential first-success across profiles.
        # Iterate, fall through on retryable outcomes. Records the
        # profile that produced the final result in profile_used.
        last_result: AttemptFixResult | None = None
        for profile in profiles:
            attempt = _attempt_one(profile, state)
            last_result = attempt
            if attempt.outcome not in _MOA_FALLTHROUGH_OUTCOMES:
                return attempt
            # Fallthrough: continue to the next profile.
        # All profiles fell through. Return the last attempt's result
        # (which is the most-recent failure mode, not necessarily the
        # most severe — e.g. infra-failure on the last profile is
        # what the runner will see).
        assert last_result is not None  # loop ran at least once
        return last_result