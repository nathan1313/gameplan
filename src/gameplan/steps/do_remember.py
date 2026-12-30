"""DoRememberStep — write operator-curated notes to state.db.

Purpose: complement do_recall_prior_runs (which reads). Notes are
key/value/dimension-tagged strings the operator writes from a plan
YAML or via a dedicated "operator review" step. They survive across
runs and represent operator knowledge that may outlive the run
that created it.

State keys read:
  - state.remember_key       str.  REQUIRED. The key the note is
                                    stored under (e.g.
                                    "owner_pref", "ticket_quirk",
                                    "merge_conflict_pattern").
  - state.remember_value     str.  REQUIRED. The note body. Can be
                                    long-form text.
  - state.remember_tags      str.  Optional. Comma-separated tags
                                    for ad-hoc filtering.
                                    (e.g. "urgent, infra, billing")
  - state.remember_ticket_id  int.  Optional. Defaults to the run's
                                    ticket_id if not set.
  - state.remember_run_id    str.  Optional. Defaults to the current
                                    run_id (carried in step_state).

State keys written:
  - state.remember_note_id   int.  The DB row id of the inserted note.

Outcomes:
  - "success": note persisted. The summary carries the note id.
  - "failure": missing required key/value. NOT an infra-failure —
               operator forgot to wire the state. Plan should route
               to a halt or skip (NOT a halt-as-needs_human unless
               the operator wants to be paged).
  - "infra-failure": DB unreachable.

Examples in plan YAML:

    - id: remember_owner
      step: do_remember
      profiles: []
      # operator fills remember_key/remember_value at run-seed time

    - id: leave_breadcrumb
      step: do_remember
      profiles: []
      # remember_key/value/tags set elsewhere in the pipeline
      # via state mutation
"""

from __future__ import annotations

from typing import Any, Optional

from gameplan.core.sqlite import GameplanDB
from gameplan.step import Step, StepResult, step


@step
class DoRememberStep(Step):
    """Persist an operator note to state.db."""

    EXPECTED_OUTCOMES: tuple[str, ...] = ("success", "failure", "infra-failure")

    name = "do_remember"

    def run(self, state: dict[str, Any], profiles: list[Any]) -> StepResult:
        del profiles  # unused; DB write, not an LLM call

        key = state.get("remember_key")
        value = state.get("remember_value")
        if not key or not isinstance(key, str):
            return StepResult.failure(
                summary="remember aborted: missing or empty state.remember_key",
            )
        if not value or not isinstance(value, str):
            return StepResult.failure(
                summary="remember aborted: missing or empty state.remember_value",
            )

        tags = state.get("remember_tags")
        if tags is not None and not isinstance(tags, str):
            return StepResult.failure(
                summary=(
                    f"remember aborted: state.remember_tags must be "
                    f"a comma-separated string, got {type(tags).__name__}"
                ),
            )

        # Project / ticket / run_id — pulled from runner context when
        # available, otherwise operator-supplied. We use defensive
        # .get() throughout; missing fields fall back to sensible
        # defaults rather than failing.
        project = (
            state.get("remember_project")
            or state.get("project")
            or "default"
        )
        ticket_id: Optional[int] = state.get("remember_ticket_id")
        if ticket_id is None:
            # Fall back to the run's ticket_id (set by the runner)
            ticket_id = state.get("ticket_id")
        run_id: Optional[str] = state.get("remember_run_id")
        if run_id is None:
            run_id = state.get("run_id")

        try:
            # Read DEFAULT_DB_PATH at call time (same lesson as
            # do_recall_prior_runs: the GameplanDB default arg
            # is bound at function-definition time).
            import gameplan.core.sqlite as sqlite_mod
            db = GameplanDB(db_path=sqlite_mod.DEFAULT_DB_PATH)
        except Exception as e:
            return StepResult(
                outcome="infra-failure",
                data={"summary": f"remember infra-failure: cannot open state.db: {e}"},
            )

        try:
            note_id = db.insert_note(
                run_id=run_id,
                project=project,
                ticket_id=int(ticket_id) if ticket_id is not None else None,
                key=key,
                value=value,
                tags=tags,
            )
        except Exception as e:
            return StepResult(
                outcome="infra-failure",
                data={"summary": f"remember infra-failure: insert failed: {e}"},
            )

        # Make the note_id visible to downstream steps via state.
        state["remember_note_id"] = note_id
        return StepResult.success(
            note_id=note_id,
            note_key=key,
            note_tags=tags,
            summary=f"remember: note {note_id} stored under key {key!r}",
        )
