"""Plan truncation + state seeding for `gameplan run --continue-from <run-id>`.

Issue #148. Given a failed run_id and a plan, return:

1. A new plan with the already-succeeded steps removed (so the runner
   only walks the un-finished work).
2. An initial `last_result_data` dict carrying the summaries of the
   last successful step forward — same shape the runner's
   `_carry_forward` would produce.

The CLI uses both to resume without re-running completed steps.

## Why truncate instead of "skip" flag inside runner

Same reason as `--only-step` (issue #111): the DAG walker in
`Runner.run()` already has clean semantics for "this is the plan,
walk it". Adding a "skip this node" flag would touch the DAG code,
which is the most-bug-prone part of the runner. Truncating the plan
upstream keeps the runner simple.

## Why a new module

The pre-existing `gameplan/resume.py` handles `RunState` field
hydration (transient counters, attempt logs, etc.). This module is
about plan-level truncation + state seeding from the persisted
step_results. Different layer, different name.
"""
from __future__ import annotations

from typing import Any, Optional

from gameplan.core.sqlite import GameplanDB
from gameplan.plan import Gameplan


def _step_outcomes_by_id(db: GameplanDB, run_id: str) -> dict[str, str]:
    """For each step_id, return the LAST attempt's outcome string.

    Uses the highest `attempt` number per step_id to pick the latest
    attempt. `list_step_results` orders rows by ts ASC and includes
    the `attempt` column for every row.

    Returns dict mapping step_id → outcome. Empty dict if the run
    has no step_results.
    """
    rows = db.list_step_results(run_id)
    by_attempt: dict[str, dict] = {}
    for r in rows:
        sid = r.get("step_id", "")
        existing = by_attempt.get(sid)
        if existing is None or (r.get("attempt") or 0) > (existing.get("attempt") or 0):
            by_attempt[sid] = r
    return {
        sid: (r.get("outcome") or "")
        for sid, r in by_attempt.items()
    }


def truncate_plan_after_first_failure(
    plan: Gameplan,
    step_outcomes: dict[str, str],
) -> tuple[Gameplan, str | None]:
    """Drop the prefix of steps whose outcome was 'success'.

    Walks the plan in declared order until it hits a step whose
    outcome is missing, "failure", "needs_human", or anything other
    than "success". Returns the truncated plan and the id of the
    step we resume from (or None if the original run was already
    fully successful).

    Edges that reference a dropped step are filtered out so the DAG
    doesn't reference unknown step ids.

    If all steps were successful, returns (plan, None) and the
    caller should print "nothing to resume" and exit.
    """
    declared_order = list(plan.steps)
    resume_idx: Optional[int] = None
    for i, step in enumerate(declared_order):
        outcome = step_outcomes.get(step.id)
        if outcome != "success":
            resume_idx = i
            break

    if resume_idx is None:
        return plan, None

    keep_steps = declared_order[resume_idx:]
    kept_ids = {s.id for s in keep_steps}
    keep_edges = [e for e in plan.edges if e.source in kept_ids]

    return Gameplan(
        name=plan.name,
        steps=list(keep_steps),
        edges=keep_edges,
    ), keep_steps[0].id


def seed_state_from_run(
    db: GameplanDB,
    run_id: str,
) -> dict[str, Any]:
    """Build a `last_result_data` dict from the persisted step_results.

    Picks the most-recent attempt's `summary` for each step_id; the
    runner's `_carry_forward` will merge these into the running
    state. Returns {} if the run had no step_results.
    """
    rows = db.list_step_results(run_id)
    if not rows:
        return {}
    by_step_latest: dict[str, dict] = {}
    for r in rows:
        sid = r.get("step_id", "")
        existing = by_step_latest.get(sid)
        if existing is None or (r.get("attempt") or 0) > (existing.get("attempt") or 0):
            by_step_latest[sid] = r

    # The runner passes last_result_data.update(_carry_forward(...))
    # between steps. We seed it with the persisted summaries so the
    # first step of the resumed run sees the same carry-forward it
    # would have seen at the corresponding point in the original run.
    seed: dict[str, Any] = {}
    for sid, r in by_step_latest.items():
        summary = r.get("summary")
        if summary:
            seed[sid] = summary
        # Always carry the branch forward if known — that's how the
        # coder's branch survives across attempts.
        if r.get("branch"):
            seed["branch"] = r["branch"]
    return seed


def format_resume_banner(
    plan_name: str,
    run_id: str,
    from_step_id: str,
    skipped_count: int,
) -> str:
    """Human-readable banner printed by `gameplan run --continue-from`.

    Example: `[resume] plan=two-step run_id=abc12345 from step=do_validate (skipped 2 prior step(s))`
    """
    return (
        f"[resume] plan={plan_name} run_id={run_id} "
        f"from step={from_step_id} "
        f"(skipped {skipped_count} prior step(s))"
    )
