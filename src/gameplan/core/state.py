"""RunState — typed shell for the executor.

The shape matches SPEC.md §Top-level architecture. The state object
is passed between steps; each step reads from it, mutates it, and
returns a result dict. The runner merges the result dict into
state.steps[step_name] for run-history persistence.

Field semantics:
- run_id: 8-char hex UUID. Cross-cutting identifier for lockfile,
  worktree path, log dir, run record, cost entries.
- status: running | completed | failed | needs_human
- steps: dict keyed by step.id (not step name) for readability
- cost_usd: sum of cost_ledger entries for this run, refreshed
  on every step that records cost
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class RunState(BaseModel):
    """Typed shell for the executor. Mutated in place by each step."""

    # Identity
    run_id: str
    project: str
    ticket_id: int

    # Timing
    started_at: datetime
    ended_at: Optional[datetime] = None

    # Top-level status. Steps mutate state.steps[step_id]; the runner
    # derives a final status from the aggregate.
    status: str = "running"  # running | completed | failed | needs_human

    # Issue data (populated by fetch_issue step)
    issue: dict[str, Any] = Field(default_factory=dict)
    branch: Optional[str] = None
    # The orchestrator-assigned branch the coder MUST commit on. Set
    # by the runner before the first step; the coder template binds
    # to it and the validator reviews it. Deterministic per run.
    expected_branch: Optional[str] = None
    pr_url: Optional[str] = None

    # Per-step results: state.steps[step_id] = result_dict from step
    steps: dict[str, dict[str, Any]] = Field(default_factory=dict)

    # Cost (USD) accumulated across all step profile calls
    cost_usd: float = 0.0

    # Optional error string if status == failed
    error: Optional[str] = None

    # Retry context: the runner writes the prior attempt's failure
    # summary + branch + cumulative failures list here so the next
    # attempt of a step has context. Bug #48 fix.
    previous_failure_summary: str = ""
    failures: list[dict[str, Any]] = Field(default_factory=list)

    # Step override map: state.overrides[step_id] = "profile1,profile2"
    # Set by --profile-override CLI flag.
    overrides: dict[str, str] = Field(default_factory=dict)

    # CLI flags (operator-set, survive resume)
    skip_tests: bool = False
    test_mode: str = "default"
    defer_sim_tests: bool = False
    use_openrouter_fallback: bool = False
    use_kimi: bool = True
    use_openrouter_validator: bool = False

    # Loop counters (reset on resume, not on fresh)
    attempt: int = 0
    reframe_count: int = 0
    infra_retried: bool = False
    same_model_retry_used: bool = False
    last_coder_discovery: bool = False
    fast_path_active: bool = False
    fast_path_trivial_success: bool = False
    fast_attempt_count: int = 0
    deep_path_active: bool = False
    deep_path_specialist_count: int = 0
    deep_path_specialist_outcomes: dict[str, Any] = Field(default_factory=dict)
    attempt_log: list[dict[str, Any]] = Field(default_factory=list)

    # Mid-run failure tracking
    review_reason: str = ""
    reframe_analysis: str = ""
    max_attempts: int = 3
    max_reframes: int = 3

    # Outcome: pending | fixed | cannot-fix | needs-human | pr-failed | skipped-task
    outcome: str = "pending"

    # Worktree path for the run (set by Runner after worktree.create())
    worktree_path: Optional[str] = None
    # The main project checkout (set by Runner at run start). Steps
    # read openspec changes from HERE, not the worktree — planning
    # artifacts are uncommitted in the operator's checkout.
    project_dir: Optional[str] = None

    def step_result(self, step_id: str) -> dict[str, Any]:
        """Return the result dict for a step, or an empty dict."""
        return self.steps.get(step_id, {})

    def record_step_result(self, step_id: str, result: dict[str, Any]) -> None:
        """Merge a step's result into state.steps[step_id]."""
        self.steps[step_id] = result

    def is_done(self) -> bool:
        """Idle/finished status predicates."""
        return self.status in {"completed", "failed", "needs_human"}

    def duration_seconds(self) -> float:
        """Wall-clock duration. Returns 0 if not yet ended."""
        if self.ended_at is None:
            return 0.0
        return (self.ended_at - self.started_at).total_seconds()
