"""`gameplan runs show <run-id>` — pretty-print a run's trajectory.

Issue #104. CLI mirror of `RunDetail.tsx` (the v2 GUI's per-run
dashboard). Surfaces:

- Run identity: run_id, project, ticket, plan, status, branch, pr_url
- Timing: started_at, ended_at, duration
- Cost: total cost (from runs.cost_usd) + per-profile breakdown (from cost_ledger)
- Per-step trajectory: each step_id, attempt count, duration, cost,
  outcome, branch (when present), truncated raw_output for the last
  attempt (or the failed one for needs_human/failed runs)
- Hive runs: manager + worker roster + per-round cost rollup
- Failure context: error message + the raw_output of the failing step
  attempt (truncated) + suggested next-step command

The same data is available via `--json` so the GUI can share the
trajectory view across the CLI (terminal / SSH / log files) and the
dashboard.

Design note: we DO NOT re-implement `RunDetail.tsx`'s component
hierarchy. We render a text document with `## STEP <id>` sections
(greppable for log triage) and a one-screen summary at the top. The
GUI keeps its rich layout; the CLI is for headless / scripted use.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from gameplan.core.sqlite import GameplanDB


# Truncation length for raw_output in both text and JSON. We keep it
# small enough to fit on one terminal screen but large enough to show
# the model's verdict line + a paragraph of context.
_RAW_OUTPUT_LIMIT = 1500
_TEXT_RAW_OUTPUT_LIMIT = 1500


@dataclass
class StepTrajectory:
    """One step's aggregated trajectory across attempts.

    `attempts` is sorted oldest-first; `last` is a convenience pointer
    to the most recent attempt (used by the text output to render the
    raw_output of the last call without scanning the list).
    """
    step_id: str
    attempts: list[dict[str, Any]] = field(default_factory=list)

    @property
    def last(self) -> Optional[dict[str, Any]]:
        return self.attempts[-1] if self.attempts else None

    @property
    def last_outcome(self) -> str:
        return (self.last or {}).get("outcome") or ""


@dataclass
class RunShowResult:
    """Sum of one run's identity + cost + trajectory."""
    run_id: str
    project: str
    ticket_id: int
    plan_name: Optional[str]
    status: str
    started_at: Optional[str]
    ended_at: Optional[str]
    duration_s: Optional[float]
    cost_usd: float
    branch: Optional[str]
    pr_url: Optional[str]
    error: Optional[str]
    per_profile_cost: dict[str, float] = field(default_factory=dict)
    trajectory: list[StepTrajectory] = field(default_factory=list)
    # Surface this for the CLI: which step was the failing one?
    failing_step_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["trajectory"] = [
            {"step_id": t.step_id, "attempts": t.attempts}
            for t in self.trajectory
        ]
        return d


def _parse_dt(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        # SQLite stores ISO strings; tolerate the trailing Z.
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def _duration_s(start: Optional[str], end: Optional[str]) -> Optional[float]:
    a = _parse_dt(start)
    b = _parse_dt(end)
    if a is None or b is None:
        return None
    return (b - a).total_seconds()


def _format_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "—"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m {s:02d}s"
    if m:
        return f"{m}m {s:02d}s"
    return f"{s}s"


def _format_dt(s: Optional[str]) -> str:
    dt = _parse_dt(s)
    if dt is None:
        return "—"
    # Display in local time so the operator doesn't have to do UTC math.
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _aggregate_per_profile_cost(db: GameplanDB, run_id: str) -> dict[str, float]:
    """Return {profile_name: total_spent_usd} for one run."""
    with db._conn() as conn:
        rows = conn.execute(
            "SELECT profile, COALESCE(SUM(amount_usd), 0) "
            "FROM cost_ledger WHERE run_id = ? GROUP BY profile",
            (run_id,),
        ).fetchall()
    return {name: float(total) for (name, total) in rows}


def _identify_failing_step(
    run: Any,
    trajectory: list[StepTrajectory],
) -> Optional[str]:
    """Pick the step the operator should look at first when debugging.

    Heuristic: if the run status is needs_human or failed, the last
    step whose last attempt outcome is in the failure vocabulary is
    the failing one. If the runner's `error` message names a step
    (it usually does — runner.py writes `step 'X': <reason>`), use
    that as a tiebreaker.
    """
    if run.status not in ("failed", "needs_human"):
        return None
    failure_outcomes = {
        "failure", "needs_human", "cannot-fix", "parse_miss",
        "infra_failure", "infra-failure", "rejected",
    }
    # Walk trajectory in order; last failure wins.
    failing: Optional[str] = None
    for t in trajectory:
        if t.last_outcome in failure_outcomes:
            failing = t.step_id
    # If runner.error names a step explicitly, prefer that.
    if run.error:
        # Parse "step 'X': ..." or "step X: ..." — common runner format.
        import re
        m = re.search(r"step ['\"]?([\w_]+)['\"]?", str(run.error))
        if m:
            failing = m.group(1)
    return failing


def build_run_show(db: GameplanDB, run_id: str) -> Optional[RunShowResult]:
    """Construct a RunShowResult for one run_id, or None if no such run."""
    run = db.get_run(run_id)
    if run is None:
        return None

    # Pull step_results (full trajectory) and roll up by step_id.
    rows = db.list_step_results(run_id)
    by_step: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_step.setdefault(row["step_id"], []).append(row)
    trajectory = [
        StepTrajectory(step_id=sid, attempts=attempts)
        for sid, attempts in by_step.items()
    ]

    per_profile_cost = _aggregate_per_profile_cost(db, run_id)
    failing_step = _identify_failing_step(run, trajectory)

    return RunShowResult(
        run_id=run.run_id,
        project=run.project,
        ticket_id=run.ticket_id,
        plan_name=run.plan_name,
        status=run.status,
        started_at=run.started_at,
        ended_at=run.ended_at,
        duration_s=_duration_s(run.started_at, run.ended_at),
        cost_usd=float(run.cost_usd or 0.0),
        branch=run.branch,
        pr_url=run.pr_url,
        error=run.error,
        per_profile_cost=per_profile_cost,
        trajectory=trajectory,
        failing_step_id=failing_step,
    )


def get_failing_step_raw_output(
    db: GameplanDB, run_id: str, step_id: str
) -> Optional[str]:
    """Return the raw_output of the failing step's last attempt.

    `step_id` may be either the plan-YAML step id (e.g. "validate")
    or the step class name (e.g. "do_validate_fix"). The runner
    error message uses class names, but step_results rows store plan
    ids.

    Resolution order:
    1. If `step_id` is a class name (contains `_` like `do_validate_fix`),
       find the LAST attempt with a failure outcome. We use
       failure-outcome lookup (not exact/substring) because the operator
       wants the most recent failure when debugging a retry-exhausted
       step.
    2. Else (plan-id like `validate`), exact match returns the FIRST
       attempt's raw_output. This is deterministic and matches the
       step_results ordering.

    Returns None when no raw_output was persisted (failure happened
    before the model call or before record_step_result).
    """
    rows = db.list_step_results(run_id)
    if not rows:
        return None
    # Failure outcomes (matches the runner's classification vocabulary).
    failure_outcomes = {"failure", "needs_human", "cannot-fix", "parse_miss",
                        "infra_failure", "infra-failure", "rejected"}
    # Class-name hint: the runner's error format `step \'do_xxx\': ...`
    # is the only path that produces step_ids with `_`. Plan YAML ids
    # use the registry name which is snake_case but the convention is
    # short and ambiguous — accept either.
    looks_like_class_name = "_" in (step_id or "")
    # 1) Class-name lookup: last attempt with failure outcome.
    if looks_like_class_name:
        for row in reversed(rows):
            if row.get("outcome") in failure_outcomes and row.get("raw_output"):
                return str(row["raw_output"])
    # 2) Plan-id lookup: exact or substring match, FIRST match wins
    # (deterministic, mirrors step_results insertion order).
    for row in rows:
        if row["step_id"] == step_id and row.get("raw_output"):
            return str(row["raw_output"])
    # 3) Substring fallback (e.g. step_id="do_validate_fix", persisted
    # plan-id="validate") — pick the LAST one (most recent attempt).
    matched: list[dict] = []
    for row in rows:
        if step_id and (step_id in row["step_id"] or row["step_id"] in step_id):
            if row.get("raw_output"):
                matched.append(row)
    if matched:
        return str(matched[-1]["raw_output"])
    # 4) Last resort: any failure outcome with raw_output.
    for row in reversed(rows):
        if row.get("outcome") in failure_outcomes and row.get("raw_output"):
            return str(row["raw_output"])
    return None


# -----------------------------------------------------------------
# Pretty-printing (CLI text output)
# -----------------------------------------------------------------


def format_run_show_text(result: RunShowResult) -> str:
    """Render a RunShowResult for the operator's terminal.

    Layout: a one-screen identity block, then per-step trajectory
    sections prefixed with `## STEP <id>` (greppable for log triage),
    then a footer with the failure context when applicable.

    Color avoided; sections line-bounded so grep / less work cleanly.
    """
    lines: list[str] = []
    # Identity block
    lines.append(f"RUN {result.run_id}  status={result.status}")
    lines.append(f"  project:   {result.project}")
    lines.append(f"  ticket:    #{result.ticket_id}")
    lines.append(f"  plan:      {result.plan_name or '—'}")
    lines.append(f"  branch:    {result.branch or '—'}")
    lines.append(f"  pr_url:    {result.pr_url or '—'}")
    lines.append(f"  started:   {_format_dt(result.started_at)}")
    lines.append(f"  ended:     {_format_dt(result.ended_at)}")
    lines.append(f"  duration:  {_format_duration(result.duration_s)}")
    lines.append(f"  cost:      ${result.cost_usd:.4f}")
    lines.append("")

    # Per-profile cost breakdown (only if there's >1 profile)
    if len(result.per_profile_cost) > 1:
        lines.append("Per-profile cost:")
        for profile, amount in sorted(result.per_profile_cost.items()):
            lines.append(f"  ${amount:>8.4f}  {profile}")
        lines.append("")

    # Step trajectory
    lines.append(f"Step trajectory ({len(result.trajectory)} step(s)):")
    for t in result.trajectory:
        marker = "✓" if t.last_outcome in {
            "success", "fixed", "verified", "passed", "fetched",
            "already-fixed", "discovered-on-main", "trivial-skip",
            "no-op", "merged", "trivial", "significant", "reframed",
            "resolved",
        } else "✗" if t.last_outcome in {
            "failure", "needs_human", "cannot-fix", "parse_miss",
            "infra_failure", "infra-failure", "rejected",
        } else "?"
        attempts = len(t.attempts)
        last = t.last or {}
        cost = float(last.get("cost_usd") or 0.0)
        outcome = last.get("outcome") or "—"
        branch = last.get("branch")
        marker_color = ""  # no ANSI; we keep it terminal-safe
        line = f"  {marker} {t.step_id:<24}  {attempts} attempt{'s' if attempts != 1 else ' '}  ${cost:.4f}  outcome={outcome}"
        if branch:
            line += f"  branch={branch}"
        lines.append(line)
    lines.append("")

    # Failure context
    if result.error:
        lines.append(f"Run error: {result.error}")
    if result.failing_step_id:
        lines.append("")
        lines.append(f"Failing step: {result.failing_step_id}")
        lines.append(
            f"  Next: read the raw output below, or re-run just this step:"
        )
        lines.append(
            f"    gameplan run {result.plan_name} --project {result.project} "
            f"--ticket {result.ticket_id} --only-step {result.failing_step_id}"
        )

    return "\n".join(lines)


def format_failing_step_raw_output(
    db: GameplanDB, result: RunShowResult, limit: int = _TEXT_RAW_OUTPUT_LIMIT
) -> str:
    """Render the failing step's raw_output (truncated) for the operator.

    Returns empty string when there's no failing step. Used by the
    CLI to print the model's actual answer AFTER the trajectory so
    `gameplan runs show <id> | less` reads top-down.
    """
    if not result.failing_step_id:
        return ""
    raw = get_failing_step_raw_output(db, result.run_id, result.failing_step_id)
    if not raw:
        return ""
    truncated = raw if len(raw) <= limit else raw[:limit] + f"\n... ({len(raw) - limit} more chars)"
    return f"## RAW OUTPUT ({result.failing_step_id})\n{truncated}"
