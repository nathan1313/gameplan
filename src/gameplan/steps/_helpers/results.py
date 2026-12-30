"""Typed Result structs per step type.

Legacy orchestrator used a single mega-state object with 30+ fields
that every step mutated. Gameplan uses one Result struct per step
type. Deciders accept only the relevant sub-struct.

Why: type safety, no implicit field-sharing across steps, and each
step's contract is documented by its Result type.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Optional


OutcomeStr = Literal[
    "fixed", "already-fixed", "cannot-fix", "infra-failure",
    "rejected", "verified", "needs-human", "passed", "failed",
    "deferred", "skipped",
    # Fast Classifier gate: do_validate_fix skipped the review on a
    # trivial diff (crewai-pipeline's validator_bypassed, reborn).
    "trivial-skip",
    # Added by outcome-gate change: the step-result vocabulary after
    # hermes -> step outcome normalization.
    "success", "discovered-on-main",
    # do_merge_pr merged the PR (squash, auto with sync fallback).
    "merged",
# do_reframe produced a new approach for the retry.
    "reframed",
    # do_merge_pr found the PR CONFLICTING (routable to the
    # resolver); do_resolve_conflicts resolved them.
    "conflicting", "resolved",
    # do_jev_classify routing outcomes (TypeSafe AI System One):
    # noul threshold crossings + score bands. The chosen option
    # id for `choice` questions is also a routable outcome but
    # comes from the runtime, not this vocabulary — see
    # JevClassifyResult.outcome.
    "pass", "fail", "high", "medium", "low",
]


@dataclass
class FetchIssueResult:
    """Output of fetch_issue step."""
    issue_number: int
    title: str = ""
    body: str = ""
    labels: list[str] = field(default_factory=list)
    project_repo: str = ""
    outcome: OutcomeStr = "fetched"
    # Rendered openspec change (issue-<N>) for the coder prompt.
    # Empty when the issue was never planned.
    openspec_context: str = ""


@dataclass
class AttemptFixResult:
    """Output of do_attempt_fix step."""
    outcome: OutcomeStr = "cannot-fix"
    summary: str = ""
    branch: str = ""
    is_on_main: bool = False  # true if the work is already on origin/main (no diff needed)
    cost_usd: float = 0.0
    raw_output: str = ""
    # Which profile/model produced this attempt (cost attribution)
    profile_name: str = ""
    model: str = ""
    # Unified diff of branch vs origin/main (truncated at 8000 chars
    # with a [truncated] marker). Empty for already-fixed/no-diff.
    # Epic #5 AC #3: the step records the diff it produced.
    diff: str = ""


@dataclass
class ValidateFixResult:
    """Output of do_validate_fix step."""
    outcome: OutcomeStr = "verified"  # verified | rejected | infra-failure | needs-human
    summary: str = ""
    is_on_main: bool = False  # validated the claim the fix is already on main
    cost_usd: float = 0.0
    raw_output: str = ""
    profile_name: str = ""
    model: str = ""
    # The VERDICT line's value (VERIFIED | REJECTED | UNKNOWN) —
    # telemetry; outcome is already mapped from it when present.
    verdict: str = ""
    # True when the primary validator failed and a fallback
    # produced this result (the old system's verdict_source —
    # degradation must be visible, never silent).
    fallback_used: bool = False


@dataclass
class RunTestsResult:
    """Output of do_run_tests step."""
    outcome: OutcomeStr = "passed"  # passed | failed | deferred | infra-failure
    test_log: str = ""
    test_log_path: str = ""
    cost_usd: float = 0.0


@dataclass
class CreatePrResult:
    """Output of do_create_pr step."""
    outcome: OutcomeStr = "fixed"
    pr_url: str = ""
    summary: str = ""
    branch: str = ""
    cost_usd: float = 0.0


@dataclass
class ResolveConflictsResult:
    """Output of do_resolve_conflicts step."""
    outcome: OutcomeStr = "resolved"  # resolved | needs-human
    summary: str = ""
    cost_usd: float = 0.0
    profile_name: str = ""


@dataclass
class ReframeResult:
    """Output of do_reframe step."""
    outcome: OutcomeStr = "reframed"  # reframed | needs-human
    summary: str = ""
    # The full new-approach text; do_attempt_fix appends it to the
    # coder prompt on the retry.
    reframe_guidance: str = ""
    cost_usd: float = 0.0
    profile_name: str = ""


@dataclass
class MergePrResult:
    """Output of do_merge_pr step."""
    outcome: OutcomeStr = "merged"  # merged | needs-human | failed | skipped
    pr_url: str = ""
    summary: str = ""
    method: str = ""
    cost_usd: float = 0.0


@dataclass
class JevClassifyResult:
    """Output of do_jev_classify step.

    Jev returns typed, calibrated probabilities instead of generated
    text. The `outcome` field is chosen to be DIRECTLY routable on
    an Edge.condition:

    - noul   question: outcome is "pass" if noul >= threshold,
      else "fail". The raw `score` field carries the noul itself.
    - choice question: outcome is the chosen option id (a routing
      string the DAG can branch on — e.g. condition: "billing").
      The `choice` field carries the same id for clarity.
    - score  question: outcome is "high" / "medium" / "low" based on
      bands (>=0.66, 0.33..0.66, <0.33). The raw `score` field
      carries Jev's weighted score.

    Conservative-on-failure: any JevError → outcome="infra-failure",
    `error` is set to the message. We never fake a verdict.

    The `input_tokens` / `output_tokens` / `cost_usd` fields are
    here so the runner can attribute spend without needing the
    raw Jev response.
    """
    outcome: OutcomeStr = "infra-failure"
    # Which question primitive Jev answered.
    question_type: str = ""  # "noul" | "choice" | "score"
    # Raw calibrated signal: noul value (0..1) for noul questions,
    # weighted score (0..1) for score questions, None for choice
    # (the categorical answer is the outcome instead).
    score: Optional[float] = None
    # Jev's calibrated confidence in [0,1]. Surfaces the model's
    # certainty — useful for telemetry and gating high-impact
    # decisions behind a minimum confidence.
    confidence: float = 0.0
    # Chosen option id for choice questions; None otherwise.
    choice: Optional[str] = None
    # Full probability distribution for choice/score; None for noul.
    probabilities: Optional[dict[str, float]] = None
    # Jev model id that answered (e.g. "jev-latest" or "jev-1.13.0").
    model: str = ""
    # One-line human summary (e.g. "jev noul=0.92 (pass); conf=0.88").
    summary: str = ""
    # Usage + cost attribution (input is $0.042/MTok; output is free).
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    # Error message when the call failed; outcome="infra-failure".
    error: Optional[str] = None