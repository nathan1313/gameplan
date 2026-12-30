"""Resume helper — handle resume hydration before step execution.

Legacy code embedded 100+ lines of resume-logic in fetch_issue
(detecting resumed runs, resetting counters, preserving CLI flags,
clearing fast-path / deep-path flags, clearing attempt_log).

Gameplan moves this into a single helper called by Runner.run()
BEFORE the loop starts. fetch_issue becomes pure (just fetches
the issue and returns state). The runner pulls CLI flags from
environment variables or the gameplan RunConfig.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from gameplan.core.state import RunState


# Fields that survive resume (must NOT be reset). These are
# the "operator set them" flags. They're preserved across runs.
_PERSISTED_FIELDS = {
    "skip_tests",
    "test_mode",
    "defer_sim_tests",
    "use_openrouter_fallback",
    "use_kimi",
    "use_openrouter_validator",
}


# Fields to reset on resume. Each entry: (field_name, reset_value)
_RESET_FIELDS: list[tuple[str, Any]] = [
    ("attempt", 0),
    ("reframe_count", 0),
    ("infra_retried", False),
    ("same_model_retry_used", False),
    ("branch", None),
    ("pr_url", ""),
    ("outcome", "pending"),
    ("last_coder_discovery", False),
    ("fast_path_active", False),
    ("fast_path_trivial_success", False),
    ("fast_attempt_count", 0),
    ("deep_path_active", False),
    ("deep_path_specialist_count", 0),
    ("deep_path_specialist_outcomes", {}),
    ("attempt_log", []),
]


@dataclass
class ResumeConfig:
    """CLI flags that survive resume (operator-set)."""
    skip_tests: bool = False
    test_mode: str = "default"
    defer_sim_tests: bool = False
    use_openrouter_fallback: bool = False
    use_kimi: bool = True
    use_openrouter_validator: bool = False


def hydrate_state(
    state: RunState,
    cli_flags: ResumeConfig,
    *,
    is_resume: bool,
) -> None:
    """Reset transient run-state fields on resume.

    Called by Runner.run() between restored-state and the step loop.
    On a fresh run (is_resume=False), this is a no-op except for
    persisting CLI flags.

    CLI flags (ResumeConfig) are always applied — they survive across
    runs because the operator set them.

    Transient fields (counters, attempts, branch, etc.) are only
    reset if this is a resume. Fresh runs have these as their
    dataclass defaults already.
    """
    # Always apply CLI flags (operator-set, survive resume)
    state.skip_tests = cli_flags.skip_tests
    state.test_mode = cli_flags.test_mode
    state.defer_sim_tests = cli_flags.defer_sim_tests
    if not is_resume:
        return
    for field_name, reset_value in _RESET_FIELDS:
        setattr(state, field_name, reset_value)


def detect_resume(state: RunState) -> bool:
    """True if state was hydrated from prior run (terminal outcome set)."""
    return state.outcome not in ("", "pending")