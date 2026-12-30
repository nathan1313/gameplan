"""Tests for do_wait_for_related step + DB helpers.

The step polls GameplanDB.list_in_flight_runs until all
in-flight runs on the same project reach a target terminal
status (default: completed) or a fail terminal status.
These tests use a real temp-DB so the SQL NOT IN semantics
are exercised.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from gameplan.core.sqlite import GameplanDB


# ---------------------------------------------------------------------
# DB helper tests
# ---------------------------------------------------------------------


@pytest.fixture
def db(tmp_path: Path) -> GameplanDB:
    db_path = tmp_path / "state.db"
    return GameplanDB(db_path=db_path)


def _seed_run(
    db: GameplanDB,
    *,
    run_id: str,
    project: str = "example/project",
    ticket_id: int = 42,
    status: str = "running",
    started_at: datetime | None = None,
) -> None:
    """Insert a run row directly so we control the status field."""
    db.insert_run(
        run_id=run_id,
        ticket_id=ticket_id,
        project=project,
        status=status,
        started_at=started_at or datetime.now(timezone.utc),
        plan_name="test",
    )


class TestListInFlightRuns:
    """list_in_flight_runs returns runs whose status is NOT in
    the supplied terminal-status tuple. Default tuple excludes
    the canonical terminal set.
    """

    def test_excludes_completed_by_default(self, db: GameplanDB) -> None:
        _seed_run(db, run_id="r1", status="completed")
        _seed_run(db, run_id="r2", status="running")
        in_flight = db.list_in_flight_runs(project="example/project")
        ids = [r.run_id for r in in_flight]
        assert "r1" not in ids
        assert "r2" in ids

    def test_excludes_failed_by_default(self, db: GameplanDB) -> None:
        _seed_run(db, run_id="r1", status="failed")
        _seed_run(db, run_id="r2", status="infra-failure")
        _seed_run(db, run_id="r3", status="needs_human")
        in_flight = db.list_in_flight_runs(project="example/project")
        ids = [r.run_id for r in in_flight]
        assert ids == []

    def test_excludes_needs_human_by_default(self, db: GameplanDB) -> None:
        _seed_run(db, run_id="r1", status="needs_human")
        in_flight = db.list_in_flight_runs(project="example/project")
        ids = [r.run_id for r in in_flight]
        assert ids == []

    def test_includes_running(self, db: GameplanDB) -> None:
        _seed_run(db, run_id="r1", status="running")
        in_flight = db.list_in_flight_runs(project="example/project")
        ids = [r.run_id for r in in_flight]
        assert "r1" in ids

    def test_project_filter(self, db: GameplanDB) -> None:
        _seed_run(db, run_id="r1", project="example/project", status="running")
        _seed_run(db, run_id="r2", project="other/repo", status="running")
        in_flight = db.list_in_flight_runs(project="example/project")
        ids = [r.run_id for r in in_flight]
        assert "r1" in ids
        assert "r2" not in ids

    def test_exclude_run_id(self, db: GameplanDB) -> None:
        _seed_run(db, run_id="r1", status="running")
        _seed_run(db, run_id="r2", status="running")
        in_flight = db.list_in_flight_runs(
            project="example/project",
            exclude_run_id="r1",
        )
        ids = [r.run_id for r in in_flight]
        assert "r1" not in ids
        assert "r2" in ids

    def test_custom_exclude_statuses(self, db: GameplanDB) -> None:
        """The operator can override the terminal-status tuple.
        For example, treat 'cancelled' as still-in-flight.
        """
        _seed_run(db, run_id="r1", status="cancelled")
        _seed_run(db, run_id="r2", status="completed")
        in_flight = db.list_in_flight_runs(
            project="example/project",
            exclude_statuses=("completed",),  # cancelled counts as in-flight
        )
        ids = [r.run_id for r in in_flight]
        assert "r1" in ids
        assert "r2" not in ids


class TestListRunsByStatus:
    """list_runs_by_status returns runs whose status is IN the
    supplied tuple. Used by the step to detect when an
    in-flight run reached its target.
    """

    def test_filters_by_status(self, db: GameplanDB) -> None:
        _seed_run(db, run_id="r1", status="completed")
        _seed_run(db, run_id="r2", status="failed")
        _seed_run(db, run_id="r3", status="completed")
        rows = db.list_runs_by_status(
            project="example/project", statuses=("completed",),
        )
        ids = [r.run_id for r in rows]
        assert "r1" in ids
        assert "r2" not in ids
        assert "r3" in ids

    def test_multiple_statuses(self, db: GameplanDB) -> None:
        _seed_run(db, run_id="r1", status="completed")
        _seed_run(db, run_id="r2", status="failed")
        _seed_run(db, run_id="r3", status="running")
        rows = db.list_runs_by_status(
            project="example/project",
            statuses=("completed", "failed"),
        )
        ids = [r.run_id for r in rows]
        assert set(ids) == {"r1", "r2"}

    def test_since_filter(self, db: GameplanDB) -> None:
        old = datetime.now(timezone.utc) - timedelta(hours=2)
        new = datetime.now(timezone.utc) - timedelta(minutes=5)
        _seed_run(db, run_id="r1", started_at=old, status="completed")
        _seed_run(db, run_id="r2", started_at=new, status="completed")
        rows = db.list_runs_by_status(
            project="example/project",
            statuses=("completed",),
            since=datetime.now(timezone.utc) - timedelta(hours=1),
        )
        ids = [r.run_id for r in rows]
        assert "r1" not in ids
        assert "r2" in ids


# ---------------------------------------------------------------------
# Step validation tests
# ---------------------------------------------------------------------


class TestWaitForRelatedValidation:
    """The step fails (NOT infra-fails) when the operator forgot
    to wire the state. These tests use the validator BEFORE
    hitting the DB — they never open a GameplanDB.
    """

    def _run(self, **state_overrides) -> Any:
        from gameplan.steps.do_wait_for_related import DoWaitForRelatedStep
        state: dict[str, Any] = {
            "wait_for_project": "example/project",
            # Long enough that timeout would only fire if DB
            # poll errors out (these are pre-DB validation tests).
            "wait_for_timeout_seconds": 5,
            "wait_for_poll_interval_seconds": 0.05,
        }
        state.update(state_overrides)
        return DoWaitForRelatedStep().run(state, profiles=[])

    def test_missing_project_is_failure(self) -> None:
        result = self._run(wait_for_project=None, project=None)
        assert result.outcome == "failure"
        assert "wait_for_project" in result.data["summary"]

    def test_project_without_slash_is_failure(self) -> None:
        result = self._run(wait_for_project="no-slash")
        assert result.outcome == "failure"

    def test_overlapping_target_and_fail_is_failure(self) -> None:
        result = self._run(
            wait_for_target_statuses=["completed", "failed"],
            wait_for_fail_statuses=["failed"],
        )
        assert result.outcome == "failure"
        assert "overlap" in result.data["summary"]

    def test_non_list_target_statuses_is_failure(self) -> None:
        # A bare string is treated as a 1-element list (coerced
        # to a tuple). A number is genuinely invalid.
        result = self._run(wait_for_target_statuses=42)
        assert result.outcome == "failure"



    def test_non_list_fail_statuses_is_failure(self) -> None:
        result = self._run(wait_for_fail_statuses=42)
        assert result.outcome == "failure"


# ---------------------------------------------------------------------
# Step happy-path: no related runs
# ---------------------------------------------------------------------


class TestWaitForRelatedNoRelated:
    """When no other runs are in flight, the step returns
    success immediately (with an empty results list).
    """

    def test_no_runs_returns_success(self, tmp_path: Path, monkeypatch) -> None:
        from gameplan.steps.do_wait_for_related import DoWaitForRelatedStep
        db = GameplanDB(tmp_path / "state.db")
        import gameplan.core.sqlite as sqlite_mod
        monkeypatch.setattr(sqlite_mod, "DEFAULT_DB_PATH", tmp_path / "state.db")

        state: dict[str, Any] = {
            "wait_for_project": "example/project",
            "wait_for_timeout_seconds": 0.5,
            "wait_for_poll_interval_seconds": 0.05,
        }
        result = DoWaitForRelatedStep().run(state, profiles=[])
        assert result.outcome == "success"
        assert state.get("wait_for_related_outcome") == "all-target"
        assert state.get("wait_for_related_results") == []


# ---------------------------------------------------------------------
# Step: related run reaches target
# ---------------------------------------------------------------------


class TestWaitForRelatedTargetReached:
    """Insert a related run in 'running', then update it to
    'completed' while the step is waiting. Step should
    return success.
    """

    def test_target_reached_returns_success(
        self, tmp_path: Path, monkeypatch,
    ) -> None:
        from gameplan.steps.do_wait_for_related import DoWaitForRelatedStep
        import threading
        import time as _time

        db = GameplanDB(tmp_path / "state.db")
        _seed_run(db, run_id="sibling", status="running")
        import gameplan.core.sqlite as sqlite_mod
        monkeypatch.setattr(sqlite_mod, "DEFAULT_DB_PATH", tmp_path / "state.db")

        # Background thread updates the sibling to completed
        # after a brief delay.
        def update_sibling():
            _time.sleep(0.1)
            db.update_run("sibling", status="completed",
                          ended_at=datetime.now(timezone.utc))

        t = threading.Thread(target=update_sibling, daemon=True)
        t.start()

        state: dict[str, Any] = {
            "wait_for_project": "example/project",
            "wait_for_timeout_seconds": 5,
            "wait_for_poll_interval_seconds": 0.05,
        }
        result = DoWaitForRelatedStep().run(state, profiles=[])
        t.join(timeout=2)
        assert result.outcome == "success"
        results = state.get("wait_for_related_results", [])
        assert len(results) == 1
        assert results[0]["run_id"] == "sibling"
        assert results[0]["status"] == "completed"


# ---------------------------------------------------------------------
# Step: related run reaches fail
# ---------------------------------------------------------------------


class TestWaitForRelatedFailReached:
    """A related run that ends in 'failed' causes the step to
    return failure (not infra-failure) so the plan can route
    to needs_human.
    """

    def test_fail_reached_returns_failure(
        self, tmp_path: Path, monkeypatch,
    ) -> None:
        from gameplan.steps.do_wait_for_related import DoWaitForRelatedStep
        import threading
        import time as _time

        db = GameplanDB(tmp_path / "state.db")
        _seed_run(db, run_id="sibling", status="running")
        import gameplan.core.sqlite as sqlite_mod
        monkeypatch.setattr(sqlite_mod, "DEFAULT_DB_PATH", tmp_path / "state.db")

        def update_sibling():
            _time.sleep(0.1)
            db.update_run("sibling", status="failed",
                          ended_at=datetime.now(timezone.utc))

        t = threading.Thread(target=update_sibling, daemon=True)
        t.start()

        state: dict[str, Any] = {
            "wait_for_project": "example/project",
            "wait_for_timeout_seconds": 5,
            "wait_for_poll_interval_seconds": 0.05,
        }
        result = DoWaitForRelatedStep().run(state, profiles=[])
        t.join(timeout=2)
        assert result.outcome == "failure"
        assert state.get("wait_for_related_outcome") == "any-fail"
        results = state.get("wait_for_related_results", [])
        assert results[0]["status"] == "failed"


# ---------------------------------------------------------------------
# Step: timeout
# ---------------------------------------------------------------------


class TestWaitForRelatedTimeout:
    """If the related run never reaches a terminal status, the
    step times out and returns infra-failure.
    """

    def test_timeout_returns_infra_failure(
        self, tmp_path: Path, monkeypatch,
    ) -> None:
        from gameplan.steps.do_wait_for_related import DoWaitForRelatedStep

        db = GameplanDB(tmp_path / "state.db")
        _seed_run(db, run_id="stuck-sibling", status="running")
        import gameplan.core.sqlite as sqlite_mod
        monkeypatch.setattr(sqlite_mod, "DEFAULT_DB_PATH", tmp_path / "state.db")

        state: dict[str, Any] = {
            "wait_for_project": "example/project",
            "wait_for_timeout_seconds": 0.3,
            "wait_for_poll_interval_seconds": 0.05,
        }
        result = DoWaitForRelatedStep().run(state, profiles=[])
        assert result.outcome == "infra-failure"
        assert state.get("wait_for_related_outcome") == "timeout"
        results = state.get("wait_for_related_results", [])
        assert results[0]["run_id"] == "stuck-sibling"
        assert results[0]["status"] == "running"  # still in flight


# ---------------------------------------------------------------------
# Step: own run exclusion
# ---------------------------------------------------------------------


class TestWaitForRelatedExcludesSelf:
    """Without include_self, the step never waits on its own
    run_id (would loop forever).
    """

    def test_excludes_self(
        self, tmp_path: Path, monkeypatch,
    ) -> None:
        from gameplan.steps.do_wait_for_related import DoWaitForRelatedStep

        db = GameplanDB(tmp_path / "state.db")
        _seed_run(db, run_id="self-run", status="running")
        import gameplan.core.sqlite as sqlite_mod
        monkeypatch.setattr(sqlite_mod, "DEFAULT_DB_PATH", tmp_path / "state.db")

        state: dict[str, Any] = {
            "wait_for_project": "example/project",
            "wait_for_timeout_seconds": 0.5,
            "wait_for_poll_interval_seconds": 0.05,
            "run_id": "self-run",  # this run
        }
        result = DoWaitForRelatedStep().run(state, profiles=[])
        # No other runs; self excluded → success immediately.
        assert result.outcome == "success"


# ---------------------------------------------------------------------
# Step info integration
# ---------------------------------------------------------------------


class TestStepInfo:
    def test_parameters_listed(self) -> None:
        from gameplan.step_info import step_info
        info = step_info("do_wait_for_related")
        for key in (
            "wait_for_project", "wait_for_include_self",
            "wait_for_target_statuses", "wait_for_fail_statuses",
            "wait_for_timeout_seconds", "wait_for_poll_interval_seconds",
            "wait_for_min_started_at",
        ):
            assert key in info.parameters, f"missing parameter {key}"
