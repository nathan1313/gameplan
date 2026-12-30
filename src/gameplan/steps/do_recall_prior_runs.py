"""DoRecallPriorRunsStep — query the state DB for prior runs of
similar tickets, returning a compact recall bundle.

Purpose: in long-running pipelines an operator often wants the
coder to know about prior attempts at the same ticket — what
verdict the validator gave, what diff was committed, what the
last failure mode was. gameplan's state.db is the single source
of truth for that history; this step surfaces it without the
operator having to grep through `gameplan runs show` manually.

State keys read (all optional except `recall_ticket_id`):
  - state.recall_ticket_id      int.  REQUIRED if recall_project is set.
  - state.recall_project        str.  "owner/repo". If set, scope to
                                       that one project. If None, search
                                       across all projects the DB has
                                       records for.
  - state.recall_match_strategy "ticket_id" (default) | "branch" | "all"
                                       ticket_id: same ticket_id (the
                                          common case — "what did I try
                                          last time this ticket came up?")
                                       branch: same branch name (rare;
                                          useful after a rebase-resume)
                                       all:   most recent N runs across
                                          all tickets. Cheap "show me
                                          what the system has done."
  - state.recall_limit          int.  Max runs to return. Default 5.
  - state.recall_status_filter  str or list[str].  Restrict to runs of
                                       those statuses (e.g. "failed"
                                       to surface past failures).
  - state.recall_min_steps      int.  Only return runs that executed
                                       at least this many steps (filter
                                       out aborted runs that never got
                                       past fetch_issue).

State keys written:
  - state.recall_prior_runs     list[dict].  Newest first. Each dict:
      {
        "run_id": str,
        "ticket_id": int,
        "project": str,
        "plan_name": str,
        "status": str,
        "started_at": str,
        "ended_at": str | None,
        "branch": str | None,
        "pr_url": str | None,
        "cost_usd": float,
        "error": str | None,
        "step_summaries": list[dict],   # newest last; per step:
                                        # {step_id, outcome, summary,
                                        #  branch, cost_usd}
        "final_outcome": str | None,    # outcome of the last step, or
                                        # None if no steps executed
      }

Outcomes (StepResult.outcome):
  - "success":  recall returned >=1 prior run.
  - "failure":  no prior runs match the criteria (NOT an error — just
               nothing to recall). Caller can fall through to normal
               behavior without halting.
  - "infra-failure":  DB query failed (rare; means sqlite unreachable).

The recall is intentionally conservative — we return a compact
summary rather than raw outputs. The operator's coder profile
already has access to `gameplan runs show <run_id>` if it wants
the full record.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from gameplan.core.sqlite import GameplanDB
from gameplan.step import Step, StepResult, step


def _normalize_datetime(dt: datetime) -> datetime:
    """Normalize a datetime to UTC tz-aware.

    - Naive datetimes are treated as UTC (not local time).
      This is deterministic and environment-independent; the default
      `since` is built from ``datetime.now(timezone.utc)``, so matching
      that convention here avoids the TypeError from mixing naive/aware.
    - Aware datetimes are converted to UTC.

    Returns a tz-aware UTC datetime in all cases.
    """
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_since(since_str: str) -> datetime:
    """Parse a since override string and normalize to UTC tz-aware.

    Handles three cases:
    1. Naive ISO string (e.g. "2024-01-01") — treated as UTC, not local
       time. Deterministic and environment-independent.
    2. tz-aware ISO string with explicit offset
       (e.g. "2024-01-01T00:00:00+05:00") — converted to UTC.
    3. tz-aware ISO string with Z suffix
       (e.g. "2024-01-01T00:00:00Z") — already UTC, returned as-is.

    Raises ValueError for malformed input.
    """
    try:
        dt = datetime.fromisoformat(since_str)
    except ValueError as e:
        raise ValueError(
            f"recall_since is not a valid ISO 8601 timestamp: {since_str!r} ({e})"
        ) from e
    return _normalize_datetime(dt)


@step
class DoRecallPriorRunsStep(Step):
    """Recall prior runs from state.db as a hint for downstream steps."""

    # infra-failure is included so a DB error halts the run loudly;
    # the failure outcome ("nothing to recall") is intentional and
    # non-blocking.
    EXPECTED_OUTCOMES: tuple[str, ...] = ("success", "failure", "infra-failure")

    name = "do_recall_prior_runs"

    def run(self, state: dict[str, Any], profiles: list[Any]) -> StepResult:
        # `profiles` unused — DB query, not an LLM call.
        del profiles

        strategy = str(state.get("recall_match_strategy", "ticket_id"))
        if strategy not in ("ticket_id", "branch", "all"):
            return _infra(
                state,
                f"recall_match_strategy must be one of ticket_id|branch|all, "
                f"got {strategy!r}",
            )

        limit = int(state.get("recall_limit", 5))
        if limit < 1 or limit > 100:
            return _infra(
                state,
                f"recall_limit must be in [1, 100], got {limit}",
            )

        # Compose the DB query.
        project: Optional[str] = state.get("recall_project")
        ticket_id: Optional[int] = state.get("recall_ticket_id")
        branch: Optional[str] = state.get("recall_branch")
        status_filter = state.get("recall_status_filter")
        if status_filter is not None and not isinstance(status_filter, (str, list)):
            return _infra(
                state,
                f"recall_status_filter must be str or list[str], got "
                f"{type(status_filter).__name__}",
            )
        if isinstance(status_filter, str):
            status_filter = [status_filter]

        # Default lookback: 90 days. Old enough to cover a quarterly
        # cycle, short enough that the DB query stays cheap.
        since = datetime.now(timezone.utc) - timedelta(days=90)
        since_override = state.get("recall_since")
        if since_override is not None:
            if isinstance(since_override, str):
                try:
                    since = _parse_since(since_override)
                except ValueError as e:
                    return _infra(state, str(e))
            elif isinstance(since_override, datetime):
                since = _normalize_datetime(since_override)
            else:
                return _infra(
                    state,
                    f"recall_since must be ISO-8601 string or datetime, got "
                    f"{type(since_override).__name__}",
                )

        try:
            # Read DEFAULT_DB_PATH at call time so tests (and any
            # future code that monkeypatches the default) take
            # effect. `GameplanDB.__init__`'s default argument is
            # bound at function-definition time, so `GameplanDB()`
            # with no args would otherwise see the OLD path.
            import gameplan.core.sqlite as sqlite_mod
            db = GameplanDB(db_path=sqlite_mod.DEFAULT_DB_PATH)
        except Exception as e:
            return _infra(state, f"could not open state.db: {e}")

        try:
            runs = db.list_runs(
                since=since,
                project=project,
                status=status_filter[0] if status_filter and len(status_filter) == 1 else None,
                limit=max(limit * 4, 20),  # overfetch; we filter in-Python
            )
        except Exception as e:
            return _infra(state, f"DB query failed: {e}")

        # Apply strategy-specific filtering.
        if strategy == "ticket_id":
            if ticket_id is None:
                return _infra(
                    state,
                    "recall_match_strategy=ticket_id requires "
                    "state.recall_ticket_id",
                )
            runs = [r for r in runs if r.ticket_id == ticket_id]
        elif strategy == "branch":
            if not branch:
                return _infra(
                    state,
                    "recall_match_strategy=branch requires "
                    "state.recall_branch",
                )
            runs = [r for r in runs if r.branch == branch]

        # Filter to runs that actually executed some work
        # (drop aborted-before-fetch_issue runs).
        min_steps = int(state.get("recall_min_steps", 0))
        if min_steps > 0:
            filtered: list = []
            for r in runs:
                step_results = db.list_step_results(r.run_id)
                if len(step_results) >= min_steps:
                    filtered.append(r)
            runs = filtered

        # Honor multi-status filter (DB.list_runs only takes one).
        if status_filter and len(status_filter) > 1:
            runs = [r for r in runs if r.status in status_filter]

        # Sort by started_at DESC (DB already does this but be safe)
        runs.sort(key=lambda r: r.started_at, reverse=True)
        runs = runs[:limit]

        # Build per-run summaries.
        summaries: list[dict[str, Any]] = []
        for r in runs:
            step_results = db.list_step_results(r.run_id)
            step_summaries = [
                {
                    "step_id": sr.get("step_id"),
                    "outcome": sr.get("outcome"),
                    "summary": sr.get("summary"),
                    "branch": sr.get("branch"),
                    "cost_usd": sr.get("cost_usd", 0.0) or 0.0,
                }
                for sr in step_results
            ]
            final_outcome = step_summaries[-1]["outcome"] if step_summaries else None
            summaries.append(
                {
                    "run_id": r.run_id,
                    "ticket_id": r.ticket_id,
                    "project": r.project,
                    "plan_name": r.plan_name,
                    "status": r.status,
                    "started_at": r.started_at,
                    "ended_at": r.ended_at,
                    "branch": r.branch,
                    "pr_url": r.pr_url,
                    "cost_usd": r.cost_usd,
                    "error": r.error,
                    "step_summaries": step_summaries,
                    "final_outcome": final_outcome,
                }
            )

        state["recall_prior_runs"] = summaries
        n = len(summaries)
        if n == 0:
            # Nothing to recall is NOT an error — the operator's plan
            # can route on this with `condition: failure` to fall
            # through to the normal flow.
            return StepResult.failure(
                recall_count=0,
                recall_strategy=strategy,
                summary="recall: no prior runs match criteria",
            )
        return StepResult.success(
            recall_count=n,
            recall_strategy=strategy,
            summary=f"recall: {n} prior run(s) for {strategy} matching criteria",
        )


def _infra(state: dict[str, Any], message: str) -> StepResult:
    """Build an infra-failure StepResult with a clear message.

    Bypasses `StepResult.failure()` (which returns outcome="failure")
    because the runner distinguishes "infra-failure" as a hard halt:
    the plan halts, the run is marked failed, and the operator is
    expected to look at the message. The static
    EXPECTED_OUTCOMES includes "infra-failure" so step info reflects
    this vocabulary.
    """
    state["recall_prior_runs"] = []
    state["recall_error"] = message
    return StepResult(
        outcome="infra-failure",
        data={"summary": f"recall infra-failure: {message}"},
    )
