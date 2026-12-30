"""DoGetRunFilesStep — read a run's file_paths list from the DB.

After a coder step (or any other diff-producing step) writes
file_paths to the runs table via db.update_run, this step
exposes the list to downstream plan steps so they can route
on it. Used by:
- do_wait_for_overlap (#175) — gate on file glob overlap
  with sibling runs
- any plan that wants to inspect what files a previous
  run touched (e.g. "should this PR also update the docs
  that the sibling PR changed?")

State keys read:
  - state.get_run_files_run_id  str.  Which run to read.
                                            Default: the current
                                            run's own run_id
                                            (from state.run_id).
  - state.get_run_files_fallback  list[str]. Returned as
                                            state.file_paths if
                                            the run has no
                                            file_paths column
                                            populated yet (so
                                            plans can rely on
                                            state.file_paths
                                            always being a list).

State keys written:
  - state.file_paths          list[str]. Files touched by
                                       the read run.
  - state.file_paths_source_run_id  str.  Echo of the run_id
                                            we read from (for
                                            debugging / logs).

Outcomes:
  - "success": file_paths read (or fallback applied).
  - "failure": bad input (e.g. run_id is empty AND
               state.run_id is also empty).

Design notes:

Why a step instead of a direct GameplanDB call from a
jinja template? Two reasons:

1. Steps are runnable + testable in isolation. Direct DB
   calls inside templates are not.
2. The fallback semantics ("if no file_paths yet, return
   empty list instead of failing") is a policy decision
   worth pinning in one place rather than re-implementing
   in every plan that uses file_paths.
"""

from __future__ import annotations

from typing import Any, Optional

from gameplan.core.sqlite import GameplanDB
from gameplan.step import Step, StepResult, step


@step
class DoGetRunFilesStep(Step):
    """Read file_paths from a run row and write state.file_paths."""

    EXPECTED_OUTCOMES: tuple[str, ...] = ("success", "failure")

    name = "do_get_run_files"

    def run(self, state: dict[str, Any], profiles: list[Any]) -> StepResult:
        del profiles  # orchestration step, not an LLM call

        target_run_id: Optional[str] = (
            state.get("get_run_files_run_id") or state.get("run_id")
        )
        if not target_run_id or not isinstance(target_run_id, str):
            return StepResult.failure(
                summary=(
                    "do_get_run_files aborted: "
                    "state.get_run_files_run_id or state.run_id must be set"
                ),
            )

        fallback = state.get("get_run_files_fallback", [])
        if not isinstance(fallback, list) or not all(
            isinstance(p, str) for p in fallback
        ):
            return StepResult.failure(
                summary=(
                    "do_get_run_files aborted: "
                    "state.get_run_files_fallback must be a list of strings"
                ),
            )

        try:
            import gameplan.core.sqlite as sqlite_mod
            db = GameplanDB(db_path=sqlite_mod.DEFAULT_DB_PATH)
            record = db.get_run(target_run_id)
        except (OSError, ValueError, KeyError) as e:
            return StepResult.failure(
                summary=f"do_get_run_files: DB error: {e}",
            )

        if record is None:
            # Run row doesn't exist yet. Return the fallback so
            # downstream steps don't fail on a missing list.
            state["file_paths"] = list(fallback)
            state["file_paths_source_run_id"] = target_run_id
            return StepResult.success(
                summary=(
                    f"do_get_run_files: run {target_run_id} not found, "
                    f"used fallback ({len(fallback)} paths)"
                ),
                file_paths=list(fallback),
                file_paths_source_run_id=target_run_id,
            )

        # record.file_paths is a list[str] after the JSON
        # deserialization in get_run (None if absent or
        # unparseable).
        file_paths = record.file_paths or list(fallback)
        if not isinstance(file_paths, list):
            file_paths = list(fallback)

        state["file_paths"] = file_paths
        state["file_paths_source_run_id"] = target_run_id
        return StepResult.success(
            summary=(
                f"do_get_run_files: read {len(file_paths)} paths "
                f"from run {target_run_id}"
            ),
            file_paths=file_paths,
            file_paths_source_run_id=target_run_id,
        )
