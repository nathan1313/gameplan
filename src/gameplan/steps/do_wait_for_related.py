"""DoWaitForRelatedStep — block until other in-flight runs on the
same repo reach a terminal state.

Coarse variant of cross-PR coordination. Doesn't try to match
overlapping files; just asks "are there other open runs on the
same project, and have they finished?"

If you need file-glob overlap matching, that's a separate step
(do_wait_for_overlap, deferred to a future issue). This step
covers the common case where the operator simply wants "don't
merge my PR while my sibling is still building".

State keys read:
  - state.wait_for_project        str.  The project to scope the
                                            wait to. Default: the
                                            current run's project
                                            (from state.project).
  - state.wait_for_include_self   bool. If True, the current run
                                            also counts as "related"
                                            and we wait on it too.
                                            Default False (skip
                                            self — otherwise we'd
                                            wait forever).
  - state.wait_for_target_statuses  list[str]. Terminal statuses
                                            that count as "done,
                                            proceed". Default
                                            ["completed"].
  - state.wait_for_fail_statuses    list[str]. Terminal statuses
                                            that count as "done,
                                            fail". Default
                                            ["failed", "infra-failure",
                                            "budget_exceeded",
                                            "needs_human",
                                            "cancelled", "timed_out"].
  - state.wait_for_timeout_seconds  float. Total wait budget.
                                              Default 1800 (30 min).
  - state.wait_for_poll_interval_seconds float. Poll period.
                                                     Default 30.
  - state.wait_for_min_started_at  ISO 8601 string. Skip runs
                                            older than this; lets
                                            the operator bound
                                            lookback. Default: 1h
                                            before now.

State keys written:
  - state.wait_for_related_results  list[dict]. Per-related-run
                                               outcome when the
                                               wait finished:
                                               [{"run_id": str,
                                                 "ticket_id": int,
                                                 "status": str,
                                                 "started_at": str,
                                                 "ended_at": str}, ...]
  - state.wait_for_related_outcome  str.  "all-target" /
                                              "any-fail" /
                                              "timeout".

Outcomes:
  - "success": every related run reached a target status.
  - "failure": at least one related run reached a fail status.
               The plan author can route however they like
               (often: halt-as-needs_human so the operator
               inspects the failed sibling before proceeding).
  - "infra-failure": timed out before any/all runs reached
                     terminal status.

Examples in plan YAML:

    - id: wait_for_sibling
      step: do_wait_for_related
      profiles: []
      # Waits up to 30 min for any other open run on the same
      # project to finish. If a sibling fails, this step halts
      # the run with outcome=failure so the plan can route it
      # to needs_human.

    - id: gate_merge_on_sibling
      step: do_wait_for_related
      profiles: []
      # Same as above, but treats "needs_human" as a pass
      # (operator already triaged the sibling — proceed).
      state.wait_for_fail_statuses: ["failed", "infra-failure",
                                      "budget_exceeded",
                                      "cancelled", "timed_out"]
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from gameplan.core.sqlite import GameplanDB
from gameplan.step import Step, StepResult, step


@step
class DoWaitForRelatedStep(Step):
    """Block until other in-flight runs on the same project terminate."""

    EXPECTED_OUTCOMES: tuple[str, ...] = ("success", "failure", "infra-failure")

    name = "do_wait_for_related"

    # The canonical "this run is done, the next step can proceed"
    # terminal statuses. The default target_statuses. Operators
    # override via state.wait_for_target_statuses.
    DEFAULT_TARGET_STATUSES = ("completed",)

    # The canonical "this run is done, but something went wrong"
    # terminal statuses. We treat reaching any of these as
    # failure of the WAIT (not failure of the related run's
    # outcome — that's the operator's job to interpret).
    DEFAULT_FAIL_STATUSES = (
        "failed", "infra-failure", "budget_exceeded",
        "needs_human", "cancelled", "timed_out",
    )

    def run(self, state: dict[str, Any], profiles: list[Any]) -> StepResult:
        del profiles  # orchestration step, not an LLM call

        # ---- 1. Resolve project + scope ----
        project = state.get("wait_for_project") or state.get("project")
        if not project or not isinstance(project, str) or "/" not in project:
            return StepResult.failure(
                summary="wait_for_related aborted: state.wait_for_project (or state.project) must be set to 'owner/repo'",
            )

        include_self = bool(state.get("wait_for_include_self", False))
        target_statuses = self._coerce_status_list(
            state.get("wait_for_target_statuses"),
            self.DEFAULT_TARGET_STATUSES,
            "wait_for_target_statuses",
        )
        if target_statuses is None:
            return StepResult.failure(
                summary="wait_for_related aborted: state.wait_for_target_statuses must be a list of strings",
            )
        fail_statuses = self._coerce_status_list(
            state.get("wait_for_fail_statuses"),
            self.DEFAULT_FAIL_STATUSES,
            "wait_for_fail_statuses",
        )
        if fail_statuses is None:
            return StepResult.failure(
                summary="wait_for_related aborted: state.wait_for_fail_statuses must be a list of strings",
            )
        # target and fail must be disjoint — otherwise the wait
        # is undecidable.
        overlap = set(target_statuses) & set(fail_statuses)
        if overlap:
            return StepResult.failure(
                summary=f"wait_for_related aborted: target_statuses and fail_statuses overlap on {sorted(overlap)!r}",
            )

        timeout_seconds = float(state.get("wait_for_timeout_seconds", 1800))
        poll_interval = float(state.get("wait_for_poll_interval_seconds", 30))

        # min_started_at bounds the lookback. Default: 1h ago.
        # Without this, a long-lived operator might have stale
        # "running" rows from yesterday that we'd wait on
        # forever.
        min_started_at = state.get("wait_for_min_started_at")
        if min_started_at is None:
            min_started_at_dt = datetime.now(timezone.utc) - timedelta(hours=1)
            min_started_at = min_started_at_dt.isoformat()
        elif isinstance(min_started_at, datetime):
            min_started_at = min_started_at.isoformat()
        elif not isinstance(min_started_at, str):
            return StepResult.failure(
                summary=f"wait_for_related aborted: state.wait_for_min_started_at must be ISO 8601 string or datetime, got {type(min_started_at).__name__}",
            )

        # ---- 2. Snapshot current run (for self-exclusion) ----
        own_run_id = state.get("run_id")

        # ---- 3. Open DB ----
        try:
            import gameplan.core.sqlite as sqlite_mod
            db = GameplanDB(db_path=sqlite_mod.DEFAULT_DB_PATH)
        except (OSError, ValueError, KeyError) as e:
            return StepResult(
                outcome="infra-failure",
                data={"summary": f"wait_for_related infra-failure: cannot open state.db: {e}"},
            )

        # ---- 4. Poll until all in-flight runs are gone ----
        deadline = time.monotonic() + timeout_seconds
        related_snapshots: dict[str, dict[str, Any]] = {}
        # Combine target + fail = "terminal" — used to filter
        # list_in_flight_runs (anything NOT in this set is
        # still in flight).
        terminal = tuple(set(target_statuses) | set(fail_statuses))

        try:
            since_dt = self._parse_iso(min_started_at)
            while True:
                # Find runs still in flight on the same project.
                in_flight = db.list_in_flight_runs(
                    project=project,  # type: ignore[arg-type]
                    exclude_run_id=own_run_id if not include_self else None,
                    exclude_statuses=terminal,
                    since=since_dt,
                    limit=50,
                )
                # Filter: skip our own run unless include_self.
                if not include_self:
                    in_flight = [r for r in in_flight if r.run_id != own_run_id]

                if not in_flight:
                    # All in-flight runs are gone. Resolve
                    # outcome by checking what status they
                    # reached.
                    break

                # Update snapshot of what we\'re waiting on.
                for r in in_flight:
                    if r.run_id not in related_snapshots:
                        related_snapshots[r.run_id] = {
                            "run_id": r.run_id,
                            "ticket_id": r.ticket_id,
                            "status": r.status,
                            "started_at": r.started_at,
                            "ended_at": r.ended_at,
                        }

                if time.monotonic() >= deadline:
                    return self._timeout_result(state, related_snapshots, terminal)
                time.sleep(poll_interval)

            # ---- 5. Decide outcome based on what happened ----
            # Look up the same run_ids now to get their final statuses.
            final_runs = db.list_runs_by_status(
                project=project,
                statuses=terminal,
                since=since_dt,
                limit=50,
            )
            seen_run_ids = set(related_snapshots.keys())
            # Build the result list, preferring the final-status
            # view of each related run.
            results: list[dict[str, Any]] = []
            any_fail = False
            for r in final_runs:
                if r.run_id in seen_run_ids:
                    results.append({
                        "run_id": r.run_id,
                        "ticket_id": r.ticket_id,
                        "status": r.status,
                        "started_at": r.started_at,
                        "ended_at": r.ended_at,
                    })
                    if r.status in fail_statuses:
                        any_fail = True
                    seen_run_ids.discard(r.run_id)

            # Runs that vanished (deleted?) — treat as fail.
            for orphan_run_id in seen_run_ids:
                snap = related_snapshots[orphan_run_id]
                results.append({
                    **snap,
                    "status": "vanished",
                    "ended_at": "",
                })
                any_fail = True

            state["wait_for_related_results"] = results
            if any_fail:
                state["wait_for_related_outcome"] = "any-fail"
                return StepResult.failure(
                    summary=f"wait_for_related: {len(results)} related run(s), some failed",
                    wait_for_related_results=results,
                )
            state["wait_for_related_outcome"] = "all-target"
            return StepResult.success(
                summary=f"wait_for_related: {len(results)} related run(s), all reached target",
                wait_for_related_results=results,
            )
        except (OSError, KeyError, ValueError) as e:
            return StepResult(
                outcome="infra-failure",
                data={
                    "summary": f"wait_for_related infra-failure: poll loop crashed: {e}",
                    "wait_for_related_results": list(related_snapshots.values()),
                },
            )

    def _timeout_result(
        self,
        state: dict[str, Any],
        related_snapshots: dict[str, dict[str, Any]],
        terminal: tuple[str, ...],
    ) -> StepResult:
        """Build the infra-failure result when we hit the timeout."""
        # Fetch the latest snapshot for each related run so the
        # operator has fresh data even though we\'re aborting.
        try:
            import gameplan.core.sqlite as sqlite_mod
            db = GameplanDB(db_path=sqlite_mod.DEFAULT_DB_PATH)
            project = state.get("wait_for_project") or state.get("project")
            if not project:
                # Shouldn't happen (we validated at entry) but
                # be defensive so the type checker is happy.
                results = list(related_snapshots.values())
                state["wait_for_related_results"] = results
                state["wait_for_related_outcome"] = "timeout"
                return StepResult(
                    outcome="infra-failure",
                    data={
                        "summary": f"wait_for_related: timed out with {len(results)} related run(s) still in flight",
                        "wait_for_related_results": results,
                    },
                )
            min_started_at_raw = state.get("wait_for_min_started_at")
            since_dt = self._parse_iso(min_started_at_raw)
            for r in db.list_in_flight_runs(
                project=project,
                exclude_statuses=terminal,
                since=since_dt,
                limit=50,
            ):
                if r.run_id in related_snapshots:
                    related_snapshots[r.run_id].update({
                        "status": r.status,
                        "ended_at": r.ended_at or "",
                    })
        except Exception:
            pass

        results = list(related_snapshots.values())
        state["wait_for_related_results"] = results
        state["wait_for_related_outcome"] = "timeout"
        return StepResult(
            outcome="infra-failure",
            data={
                "summary": f"wait_for_related: timed out with {len(results)} related run(s) still in flight",
                "wait_for_related_results": results,
            },
        )

    @staticmethod
    def _parse_iso(value: Any) -> Optional[datetime]:
        """Coerce an ISO 8601 string (or datetime, or None) into
        a datetime object suitable for GameplanDB.list_*_runs(since=).
        Returns None on failure (caller treats as no lower bound).
        """
        if value is None:
            return None
        if isinstance(value, datetime):
            return value
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value)
            except ValueError:
                return None
        return None

    @staticmethod
    def _coerce_status_list(
        value: Any,
        default: tuple[str, ...],
        field_name: str,
    ) -> Optional[tuple[str, ...]]:
        """Validate state.<field_name> is a list/tuple of strings.

        Returns the tuple, or None if validation fails (caller
        builds the failure StepResult with the field name).
        """
        if value is None:
            return default
        if isinstance(value, str):
            return (value,)
        if not isinstance(value, (list, tuple)):
            return None
        out = []
        for v in value:
            if not isinstance(v, str):
                return None
            out.append(v)
        return tuple(out)
