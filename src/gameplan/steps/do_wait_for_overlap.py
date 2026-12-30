"""DoWaitForOverlapStep — gate a run on file-glob overlap with siblings.

Finer-grained sibling coordination than do_wait_for_related.
Instead of waiting for ALL in-flight runs on the same project
to terminate, this step only waits for runs whose file_paths
intersect the caller-supplied wait_for_overlap_globs.

Use case: two PRs touch disjoint files — they shouldn't block
each other. Two PRs that both touch `src/gameplan/runner.py`
should not race at merge time — one should wait for the other.

Builds on do_get_run_files (#176): siblings' file_paths are
populated by the coder step (or any step that has the diff
handy) via `db.update_run(file_paths=...)`. This step reads
those paths and intersects them with the globs.

State keys read:
  - state.wait_for_overlap_project       str.  Default: state.project.
  - state.wait_for_overlap_include_self  bool. If True, also wait on
                                                 runs owned by the
                                                 current run_id
                                                 (usually False —
                                                 you'd otherwise
                                                 wait forever).
                                                 Default False.
  - state.wait_for_overlap_globs         list[str]. fnmatch-style
                                                     globs to
                                                     check against.
                                                     REQUIRED.
  - state.wait_for_overlap_target_statuses  list[str]. Run statuses
                                                     that count as
                                                     "done, proceed".
                                                     Default ["completed"].
  - state.wait_for_overlap_fail_statuses    list[str]. Run statuses
                                                     that count as
                                                     "done, fail".
                                                     Default ["failed",
                                                     "infra-failure",
                                                     "budget_exceeded",
                                                     "needs_human",
                                                     "cancelled",
                                                     "timed_out"].
  - state.wait_for_overlap_timeout_seconds     float. Default 1800.
  - state.wait_for_overlap_poll_interval_seconds float. Default 30.
  - state.wait_for_overlap_min_started_at  ISO 8601. Skip runs older
                                                    than this; default
                                                    1h before now.

State keys written:
  - state.wait_for_overlap_results      list[dict]. Per-overlapping-run
                                               outcome when the wait
                                               finished.
  - state.wait_for_overlap_outcome      str.  "all-target" /
                                              "any-fail" / "timeout".

Outcomes:
  - "success": every overlapping run reached a target status.
  - "failure": at least one overlapping run reached a fail status.
  - "infra-failure": timed out before all overlapping runs terminated.

Glob semantics: fnmatch, NOT regex. The operator can scan the
sibling's file_paths via do_get_run_files and visually inspect
the glob match. Regex would require another parameter for
compilation flags and the use case doesn't justify it.
"""

from __future__ import annotations

import fnmatch
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from gameplan.core.sqlite import GameplanDB
from gameplan.step import Step, StepResult, step


@step
class DoWaitForOverlapStep(Step):
    """Block until file-glob-overlapping sibling runs terminate."""

    EXPECTED_OUTCOMES: tuple[str, ...] = ("success", "failure", "infra-failure")

    name = "do_wait_for_overlap"

    DEFAULT_TARGET_STATUSES = ("completed",)
    DEFAULT_FAIL_STATUSES = (
        "failed", "infra-failure", "budget_exceeded",
        "needs_human", "cancelled", "timed_out",
    )

    def run(self, state: dict[str, Any], profiles: list[Any]) -> StepResult:
        del profiles  # orchestration step, not an LLM call

        # ---- 1. Resolve project ----
        project = state.get("wait_for_overlap_project") or state.get("project")
        if not project or not isinstance(project, str) or "/" not in project:
            return StepResult.failure(
                summary="wait_for_overlap aborted: state.wait_for_overlap_project (or state.project) must be set to 'owner/repo'",
            )

        include_self = bool(state.get("wait_for_overlap_include_self", False))

        globs = state.get("wait_for_overlap_globs")
        if not isinstance(globs, (list, tuple)) or not globs:
            return StepResult.failure(
                summary="wait_for_overlap aborted: state.wait_for_overlap_globs must be a non-empty list of fnmatch globs",
            )
        if not all(isinstance(g, str) for g in globs):
            return StepResult.failure(
                summary="wait_for_overlap aborted: state.wait_for_overlap_globs must contain only strings",
            )

        target_statuses = self._coerce_status_list(
            state.get("wait_for_overlap_target_statuses"),
            self.DEFAULT_TARGET_STATUSES,
            "wait_for_overlap_target_statuses",
        )
        if target_statuses is None:
            return StepResult.failure(
                summary="wait_for_overlap aborted: state.wait_for_overlap_target_statuses must be a list of strings",
            )
        fail_statuses = self._coerce_status_list(
            state.get("wait_for_overlap_fail_statuses"),
            self.DEFAULT_FAIL_STATUSES,
            "wait_for_overlap_fail_statuses",
        )
        if fail_statuses is None:
            return StepResult.failure(
                summary="wait_for_overlap aborted: state.wait_for_overlap_fail_statuses must be a list of strings",
            )
        overlap = set(target_statuses) & set(fail_statuses)
        if overlap:
            return StepResult.failure(
                summary=f"wait_for_overlap aborted: target_statuses and fail_statuses overlap on {sorted(overlap)!r}",
            )

        timeout_seconds = float(state.get("wait_for_overlap_timeout_seconds", 1800))
        poll_interval = float(state.get("wait_for_overlap_poll_interval_seconds", 30))

        min_started_at = state.get("wait_for_overlap_min_started_at")
        if min_started_at is None:
            min_started_at_dt = datetime.now(timezone.utc) - timedelta(hours=1)
            min_started_at = min_started_at_dt.isoformat()
        elif isinstance(min_started_at, datetime):
            min_started_at = min_started_at.isoformat()
        elif not isinstance(min_started_at, str):
            return StepResult.failure(
                summary=f"wait_for_overlap aborted: state.wait_for_overlap_min_started_at must be ISO 8601 string or datetime, got {type(min_started_at).__name__}",
            )

        own_run_id = state.get("run_id")

        # ---- 2. Open DB ----
        try:
            import gameplan.core.sqlite as sqlite_mod
            db = GameplanDB(db_path=sqlite_mod.DEFAULT_DB_PATH)
        except (OSError, ValueError, KeyError) as e:
            return StepResult(
                outcome="infra-failure",
                data={"summary": f"wait_for_overlap infra-failure: cannot open state.db: {e}"},
            )

        # ---- 3. Compute the set of overlapping runs ----
        # A "run is overlapping" means:
        # (a) it has file_paths populated,
        # (b) any of those paths match any of the globs,
        # (c) it's not the current run (unless include_self).
        # We don't filter by status here — we want to find the
        # SET of overlapping runs, then poll until they all
        # reach a terminal status.
        try:
            candidate_rows = db.list_recent_run_file_paths(
                project=project,
                since=self._parse_iso(min_started_at),
                limit=50,
            )
        except (OSError, ValueError, KeyError) as e:
            return StepResult(
                outcome="infra-failure",
                data={"summary": f"wait_for_overlap infra-failure: DB query failed: {e}"},
            )

        overlapping_run_ids: set[str] = set()
        overlap_detail: dict[str, list[str]] = {}
        for run_id, paths in candidate_rows:
            if not include_self and run_id == own_run_id:
                continue
            matched = self._match_globs(globs, paths)
            if matched:
                overlapping_run_ids.add(run_id)
                overlap_detail[run_id] = matched
        # Stash for the timeout-result code path so matched_paths
        # is preserved when we abort due to timeout.
        state["_wait_for_overlap_overlap_detail"] = overlap_detail

        if not overlapping_run_ids:
            # No overlapping runs at all — proceed immediately.
            state["wait_for_overlap_results"] = []
            state["wait_for_overlap_outcome"] = "all-target"
            return StepResult.success(
                summary="wait_for_overlap: no overlapping runs, proceeding",
                wait_for_overlap_results=[],
            )

        # ---- 4. Poll until all overlapping runs terminate ----
        terminal = tuple(set(target_statuses) | set(fail_statuses))
        deadline = time.monotonic() + timeout_seconds

        while True:
            try:
                # Get the latest status of each overlapping run.
                still_in_flight = self._still_in_flight(
                    db, project, overlapping_run_ids, terminal,
                    self._parse_iso(min_started_at),
                )
            except (OSError, ValueError, KeyError) as e:
                return StepResult(
                    outcome="infra-failure",
                    data={"summary": f"wait_for_overlap infra-failure: poll crashed: {e}"},
                )

            if not still_in_flight:
                break

            if time.monotonic() >= deadline:
                return self._timeout_result(state, db, project, overlapping_run_ids, terminal,
                                            self._parse_iso(min_started_at))
            time.sleep(poll_interval)

        # ---- 5. Classify final outcomes ----
        try:
            results, any_fail = self._classify_outcomes(
                db, project, overlapping_run_ids, target_statuses,
                fail_statuses, overlap_detail,
                self._parse_iso(min_started_at),
            )
        except (OSError, ValueError, KeyError) as e:
            return StepResult(
                outcome="infra-failure",
                data={"summary": f"wait_for_overlap infra-failure: classify crashed: {e}"},
            )

        state["wait_for_overlap_results"] = results
        if any_fail:
            state["wait_for_overlap_outcome"] = "any-fail"
            return StepResult.failure(
                summary=f"wait_for_overlap: {len(results)} overlapping run(s), some failed",
                wait_for_overlap_results=results,
            )
        state["wait_for_overlap_outcome"] = "all-target"
        return StepResult.success(
            summary=f"wait_for_overlap: {len(results)} overlapping run(s), all reached target",
            wait_for_overlap_results=results,
        )

    @staticmethod
    def _match_globs(globs: list[str], paths: list[str]) -> list[str]:
        """Return the list of paths that match any glob."""
        matched = []
        for path in paths:
            for g in globs:
                if fnmatch.fnmatch(path, g):
                    matched.append(path)
                    break
        return matched

    @staticmethod
    def _still_in_flight(
        db: GameplanDB,
        project: str,
        run_ids: set[str],
        terminal: tuple[str, ...],
        since_dt: Optional[datetime],
    ) -> set[str]:
        """Return the subset of run_ids whose status is NOT terminal."""
        all_runs = db.list_runs(project=project, since=since_dt, limit=200)
        result = set()
        for r in all_runs:
            if r.run_id in run_ids and r.status not in terminal:
                result.add(r.run_id)
        return result

    @staticmethod
    def _classify_outcomes(
        db: GameplanDB,
        project: str,
        run_ids: set[str],
        target_statuses: tuple[str, ...],
        fail_statuses: tuple[str, ...],
        overlap_detail: dict[str, list[str]],
        since_dt: Optional[datetime],
    ) -> tuple[list[dict[str, Any]], bool]:
        """Build per-run result rows + flag if any failed."""
        all_runs = db.list_runs(project=project, since=since_dt, limit=200)
        by_id = {r.run_id: r for r in all_runs}
        results = []
        any_fail = False
        seen = set()
        for run_id in run_ids:
            r = by_id.get(run_id)
            if r is None:
                # Vanished (deleted?).
                results.append({
                    "run_id": run_id,
                    "status": "vanished",
                    "started_at": "",
                    "ended_at": "",
                    "matched_paths": overlap_detail.get(run_id, []),
                })
                any_fail = True
                seen.add(run_id)
                continue
            results.append({
                "run_id": r.run_id,
                "ticket_id": r.ticket_id,
                "status": r.status,
                "started_at": r.started_at,
                "ended_at": r.ended_at,
                "matched_paths": overlap_detail.get(run_id, []),
            })
            if r.status in fail_statuses:
                any_fail = True
            seen.add(run_id)
        return results, any_fail

    @staticmethod
    def _timeout_result(
        state: dict[str, Any],
        db: GameplanDB,
        project: str,
        run_ids: set[str],
        terminal: tuple[str, ...],
        since_dt: Optional[datetime],
    ) -> StepResult:
        """Build the infra-failure result when we hit the timeout."""
        try:
            all_runs = db.list_runs(project=project, since=since_dt, limit=200)
            by_id = {r.run_id: r for r in all_runs}
        except Exception:
            by_id = {}
        # Recover overlap_detail from state so matched_paths is
        # preserved in the timeout case (same fields as the
        # success path).
        overlap_detail = state.get("_wait_for_overlap_overlap_detail") or {}
        results = []
        for run_id in run_ids:
            r = by_id.get(run_id)
            matched = overlap_detail.get(run_id, [])
            if r is None:
                results.append({
                    "run_id": run_id,
                    "status": "vanished",
                    "started_at": "",
                    "ended_at": "",
                    "matched_paths": matched,
                })
            else:
                results.append({
                    "run_id": r.run_id,
                    "ticket_id": r.ticket_id,
                    "status": r.status,
                    "started_at": r.started_at,
                    "ended_at": r.ended_at,
                    "matched_paths": matched,
                })
        state["wait_for_overlap_results"] = results
        state["wait_for_overlap_outcome"] = "timeout"
        return StepResult(
            outcome="infra-failure",
            data={
                "summary": f"wait_for_overlap: timed out with {len(results)} overlapping run(s) still in flight",
                "wait_for_overlap_results": results,
            },
        )

    @staticmethod
    def _parse_iso(value: Any) -> Optional[datetime]:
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
