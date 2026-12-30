"""DoValidateFixStep — cross-model review of the coder's diff.

Pure verb: pick a validator profile (the second profile in
profiles list, defaulting to first), render a validation prompt
targeting the coder's branch + diff, return ValidateFixResult.

The runner uses this result's outcome to decide next-step:
verified → do_run_tests or do_create_pr
rejected → next-step retry or reframe
infra-failure → retry per policy
"""

from __future__ import annotations

import logging
from typing import Any

from gameplan.step import Step, step
from gameplan.steps._helpers.results import ValidateFixResult


# Mapping table for hermes-parsed outcomes -> validator step-result
# vocabulary. Pin per OpenSpec change `outcome-gate`. The hermes parser
# returns raw strings; the runner expects the step vocabulary.
log = logging.getLogger(__name__)

_HERMES_TO_VALIDATOR_OUTCOME: dict[str, str] = {
    "verified":      "success",
    "rejected":      "rejected",
    "infra-failure": "infra-failure",
    "needs-human":   "needs-human",
    "needs_human":   "needs-human",
}


def _map_outcome(hermes_outcome: str) -> str:
    """Normalize a hermes outcome string into the validator step vocabulary."""
    return _HERMES_TO_VALIDATOR_OUTCOME.get(hermes_outcome, hermes_outcome)


@step
class DoValidateFixStep(Step):
    name = "do_validate_fix"
    # Issue #103: validator's OUTCOME contract.
    EXPECTED_OUTCOMES = ("verified", "rejected", "needs-human",
                         "infra-failure", "trivial-skip")

    def run(self, state: dict[str, Any], profiles: list[Any]) -> ValidateFixResult:
        if not profiles:
            return ValidateFixResult(outcome="needs-human", summary="no validator profiles configured")

        # Fast Classifier gate (ported from crewai-pipeline's
        # _is_trivial_diff): when the plan opts in (skip_trivial on
        # this step) and the coder's diff is trivial — <=10 +/- lines,
        # one file, no structural-change tokens — skip the
        # cross-vendor review entirely. Recorded honestly as
        # "trivial-skip" (the old system's validator_bypassed flag).
        if state.get("skip_trivial"):
            from gameplan.trivial_diff import is_trivial_diff

            if is_trivial_diff(state.get("diff", "") or ""):
                return ValidateFixResult(
                    outcome="trivial-skip",
                    summary="trivial diff — validator skipped per plan (skip_trivial)",
                    cost_usd=0.0,
                )

        # Validator chain: candidates are profiles[1:] (the profiles
        # after the coder), falling back to profiles[0] when only one
        # is configured. On retryable failures (infra-failure, parse
        # miss) the NEXT validator takes over — the old pipeline's
        # k3→M3 fallback. Chain exhaustion returns the LAST failure
        # (infra-failure surfaces loudly — key invariant:
        # credential death at the validator must never degrade into
        # a silently-shipped verdict).
        candidates = profiles[1:] if len(profiles) > 1 else profiles[:1]

        from gameplan.hermes import run_hermes_chat
        from gameplan.verdict import extract_verdict, verdict_to_outcome

        last_result = None
        verdict = ""
        step_outcome = "infra-failure"
        winner = candidates[0]
        for idx, validator_profile in enumerate(candidates):
            # Mirror the coder's prompt-state shape so validator
            # templates can reference {{state.repo}} /
            # {{state.issue_number}} without the placeholders leaking
            # through as literal text.
            prompt = validator_profile.render_prompt({
                "repo": state.get("project", ""),
                "issue_number": state.get("ticket_id", ""),
                "issue": {
                    "title": state.get("title", ""),
                    "body": state.get("body", ""),
                },
                # Review the orchestrator's expected branch, not the
                # coder's self-reported one (run b9335d5a lesson).
                "branch": state.get("expected_branch") or state.get("branch", ""),
                # The coder's report (run d233f072 mapping lesson).
                "coder_summary": state.get("coder_summary") or state.get("summary", ""),
                "previous_failures": state.get("failures", []),
            })
            result = run_hermes_chat(
                profile=validator_profile,
                user_prompt=prompt,
                cwd=state.get("worktree_path"),
                timeout=int(state.get("step_timeout", 900)),
            )
            last_result = result
            winner = validator_profile
            # The VERDICT contract wins over the generic OUTCOME
            # parse (see verdict.py). UNKNOWN falls through to the
            # generic path, never to a verdict.
            verdict = extract_verdict(result.raw_output or "")
            step_outcome = verdict_to_outcome(
                verdict,
                # Match the step's vocabulary: hermes "verified"
                # normalizes to step "success" (see the map above).
                verified="success",
                rejected="rejected",
                unknown=_map_outcome(result.outcome),
            )
            if step_outcome not in ("infra-failure", "parse_miss"):
                break
            if idx < len(candidates) - 1:
                log.info(
                    "validator %s failed (%s); falling back to %s",
                    validator_profile.name, step_outcome,
                    candidates[idx + 1].name,
                )
        assert last_result is not None
        return ValidateFixResult(
            outcome=step_outcome,
            summary=last_result.summary,
            is_on_main=("verified-on-main" in last_result.summary.lower()),
            cost_usd=last_result.cost_usd,
            raw_output=last_result.raw_output,
            profile_name=winner.name,
            model=winner.model_id,
            verdict=verdict,
            fallback_used=(winner is not candidates[0]),
        )