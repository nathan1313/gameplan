"""Tests for do_wait_for_overlap step.

Validates: input validation, fnmatch glob matching, polling
loop, outcome classification (success / failure / timeout),
self-exclusion, and step_info integration.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest


# ---------------------------------------------------------------------
# Validation tests (no DB needed)
# ---------------------------------------------------------------------


class TestValidation:
    """The step fails (NOT infra-fails) when the operator forgot
    to wire the state — before touching the DB.
    """

    def _run(self, **state_overrides) -> Any:
        from gameplan.steps.do_wait_for_overlap import DoWaitForOverlapStep
        state: dict[str, Any] = {
            "wait_for_overlap_project": "example/project",
            "wait_for_overlap_globs": ["src/**/*.py"],
            # Long timeout — these are pre-DB validation tests.
            "wait_for_overlap_timeout_seconds": 5,
            "wait_for_overlap_poll_interval_seconds": 0.05,
        }
        state.update(state_overrides)
        return DoWaitForOverlapStep().run(state, profiles=[])

    def test_missing_project_is_failure(self) -> None:
        result = self._run(wait_for_overlap_project=None, project=None)
        assert result.outcome == "failure"
        assert "wait_for_overlap_project" in result.data["summary"]

    def test_project_without_slash_is_failure(self) -> None:
        result = self._run(wait_for_overlap_project="no-slash")
        assert result.outcome == "failure"

    def test_missing_globs_is_failure(self) -> None:
        result = self._run(wait_for_overlap_globs=None)
        assert result.outcome == "failure"
        assert "wait_for_overlap_globs" in result.data["summary"]

    def test_empty_globs_is_failure(self) -> None:
        result = self._run(wait_for_overlap_globs=[])
        assert result.outcome == "failure"

    def test_non_list_globs_is_failure(self) -> None:
        result = self._run(wait_for_overlap_globs="src/*.py")
        assert result.outcome == "failure"

    def test_non_string_glob_is_failure(self) -> None:
        result = self._run(wait_for_overlap_globs=["src/*.py", 42])
        assert result.outcome == "failure"

    def test_overlapping_target_and_fail_is_failure(self) -> None:
        result = self._run(
            wait_for_overlap_target_statuses=["completed", "failed"],
            wait_for_overlap_fail_statuses=["failed"],
        )
        assert result.outcome == "failure"
        assert "overlap" in result.data["summary"]

    def test_invalid_min_started_at_type_is_failure(self) -> None:
        result = self._run(wait_for_overlap_min_started_at=42)
        assert result.outcome == "failure"


# ---------------------------------------------------------------------
# Helpers for DB-backed tests
# ---------------------------------------------------------------------


def _seed_run_with_paths(
    db,
    *,
    run_id: str,
    project: str = "example/project",
    ticket_id: int = 42,
    status: str = "running",
    paths: list[str] | None = None,
    started_at: datetime | None = None,
) -> None:
    db.insert_run(
        run_id=run_id,
        ticket_id=ticket_id,
        project=project,
        status="running",
        started_at=started_at or datetime.now(timezone.utc),
        plan_name="triage",
    )
    if paths is not None:
        db.update_run(
            run_id, status=status, ended_at=datetime.now(timezone.utc),
            file_paths=paths,
        )
    elif status != "running":
        db.update_run(run_id, status=status, ended_at=datetime.now(timezone.utc))


@pytest.fixture
def db(tmp_path: Path):
    from gameplan.core.sqlite import GameplanDB
    return GameplanDB(db_path=tmp_path / "state.db")


def _patch_db(monkeypatch, tmp_path: Path) -> None:
    import gameplan.core.sqlite as sqlite_mod
    monkeypatch.setattr(sqlite_mod, "DEFAULT_DB_PATH", tmp_path / "state.db")


# ---------------------------------------------------------------------
# No-overlap tests
# ---------------------------------------------------------------------


class TestNoOverlap:
    """When no siblings have overlapping file_paths, return success
    immediately.
    """

    def test_no_runs_returns_success(self, db, tmp_path, monkeypatch) -> None:
        _patch_db(monkeypatch, tmp_path)

        from gameplan.steps.do_wait_for_overlap import DoWaitForOverlapStep
        state: dict[str, Any] = {
            "wait_for_overlap_project": "example/project",
            "wait_for_overlap_globs": ["src/foo.py"],
            "wait_for_overlap_timeout_seconds": 2,
            "wait_for_overlap_poll_interval_seconds": 0.05,
        }
        result = DoWaitForOverlapStep().run(state, profiles=[])
        assert result.outcome == "success"
        assert state["wait_for_overlap_outcome"] == "all-target"
        assert state["wait_for_overlap_results"] == []

    def test_runs_with_disjoint_paths_returns_success(
        self, db, tmp_path, monkeypatch,
    ) -> None:
        _patch_db(monkeypatch, tmp_path)
        _seed_run_with_paths(
            db, run_id="disjoint",
            status="running",
            paths=["src/other.py", "tests/test_other.py"],
        )

        from gameplan.steps.do_wait_for_overlap import DoWaitForOverlapStep
        state: dict[str, Any] = {
            "wait_for_overlap_project": "example/project",
            "wait_for_overlap_globs": ["src/foo.py"],
            "wait_for_overlap_timeout_seconds": 2,
            "wait_for_overlap_poll_interval_seconds": 0.05,
        }
        result = DoWaitForOverlapStep().run(state, profiles=[])
        assert result.outcome == "success"


# ---------------------------------------------------------------------
# Glob matching tests
# ---------------------------------------------------------------------


class TestGlobMatching:
    """fnmatch glob intersection."""

    def test_exact_match(self, db, tmp_path, monkeypatch) -> None:
        _patch_db(monkeypatch, tmp_path)
        _seed_run_with_paths(
            db, run_id="exact", status="running",
            paths=["src/foo.py", "tests/test_foo.py"],
        )

        from gameplan.steps.do_wait_for_overlap import DoWaitForOverlapStep
        state: dict[str, Any] = {
            "wait_for_overlap_project": "example/project",
            "wait_for_overlap_globs": ["src/foo.py"],
            "wait_for_overlap_timeout_seconds": 2,
            "wait_for_overlap_poll_interval_seconds": 0.05,
        }
        result = DoWaitForOverlapStep().run(state, profiles=[])
        # Sibling overlaps and is running — we wait → times out → infra-failure
        assert result.outcome == "infra-failure"
        results = state["wait_for_overlap_results"]
        assert len(results) == 1
        assert results[0]["run_id"] == "exact"
        assert results[0]["matched_paths"] == ["src/foo.py"]

    def test_wildcard_match(self, db, tmp_path, monkeypatch) -> None:
        _patch_db(monkeypatch, tmp_path)
        _seed_run_with_paths(
            db, run_id="wildcard", status="running",
            paths=["src/foo.py", "src/bar.py"],
        )

        from gameplan.steps.do_wait_for_overlap import DoWaitForOverlapStep
        state: dict[str, Any] = {
            "wait_for_overlap_project": "example/project",
            "wait_for_overlap_globs": ["src/*.py"],
            "wait_for_overlap_timeout_seconds": 2,
            "wait_for_overlap_poll_interval_seconds": 0.05,
        }
        result = DoWaitForOverlapStep().run(state, profiles=[])
        assert result.outcome == "infra-failure"
        results = state["wait_for_overlap_results"]
        matched = results[0]["matched_paths"]
        assert "src/foo.py" in matched
        assert "src/bar.py" in matched

    def test_no_glob_matches_returns_success(
        self, db, tmp_path, monkeypatch,
    ) -> None:
        _patch_db(monkeypatch, tmp_path)
        _seed_run_with_paths(
            db, run_id="no-match", status="running",
            paths=["src/other.py", "tests/test_x.py"],
        )

        from gameplan.steps.do_wait_for_overlap import DoWaitForOverlapStep
        state: dict[str, Any] = {
            "wait_for_overlap_project": "example/project",
            "wait_for_overlap_globs": ["src/foo.py", "src/bar.py"],
            "wait_for_overlap_timeout_seconds": 2,
            "wait_for_overlap_poll_interval_seconds": 0.05,
        }
        result = DoWaitForOverlapStep().run(state, profiles=[])
        assert result.outcome == "success"

    def test_skip_runs_without_file_paths(
        self, db, tmp_path, monkeypatch,
    ) -> None:
        """Siblings with no file_paths populated don't trigger overlap."""
        _patch_db(monkeypatch, tmp_path)
        # Insert a run with no file_paths.
        db.insert_run(
            run_id="no-paths", ticket_id=42, project="example/project",
            status="running", started_at=datetime.now(timezone.utc),
            plan_name="triage",
        )

        from gameplan.steps.do_wait_for_overlap import DoWaitForOverlapStep
        state: dict[str, Any] = {
            "wait_for_overlap_project": "example/project",
            "wait_for_overlap_globs": ["*"],
            "wait_for_overlap_timeout_seconds": 2,
            "wait_for_overlap_poll_interval_seconds": 0.05,
        }
        result = DoWaitForOverlapStep().run(state, profiles=[])
        assert result.outcome == "success"


# ---------------------------------------------------------------------
# Wait + outcome classification tests
# ---------------------------------------------------------------------


class TestWaitAndClassify:
    """A running overlapping sibling blocks; updates resolve."""

    def test_overlapping_completes_returns_success(
        self, db, tmp_path, monkeypatch,
    ) -> None:
        import threading
        import time as _time
        _patch_db(monkeypatch, tmp_path)
        _seed_run_with_paths(
            db, run_id="completer", status="running",
            paths=["src/foo.py"],
        )

        def complete():
            _time.sleep(0.1)
            db.update_run(
                "completer", status="completed",
                ended_at=datetime.now(timezone.utc),
            )

        t = threading.Thread(target=complete, daemon=True)
        t.start()

        from gameplan.steps.do_wait_for_overlap import DoWaitForOverlapStep
        state: dict[str, Any] = {
            "wait_for_overlap_project": "example/project",
            "wait_for_overlap_globs": ["src/foo.py"],
            "wait_for_overlap_timeout_seconds": 5,
            "wait_for_overlap_poll_interval_seconds": 0.05,
        }
        result = DoWaitForOverlapStep().run(state, profiles=[])
        t.join(timeout=2)
        assert result.outcome == "success"
        results = state["wait_for_overlap_results"]
        assert len(results) == 1
        assert results[0]["run_id"] == "completer"
        assert results[0]["status"] == "completed"

    def test_overlapping_fails_returns_failure(
        self, db, tmp_path, monkeypatch,
    ) -> None:
        import threading
        import time as _time
        _patch_db(monkeypatch, tmp_path)
        _seed_run_with_paths(
            db, run_id="failer", status="running",
            paths=["src/foo.py"],
        )

        def fail():
            _time.sleep(0.1)
            db.update_run(
                "failer", status="failed",
                ended_at=datetime.now(timezone.utc),
            )

        threading.Thread(target=fail, daemon=True).start()

        from gameplan.steps.do_wait_for_overlap import DoWaitForOverlapStep
        state: dict[str, Any] = {
            "wait_for_overlap_project": "example/project",
            "wait_for_overlap_globs": ["src/foo.py"],
            "wait_for_overlap_timeout_seconds": 5,
            "wait_for_overlap_poll_interval_seconds": 0.05,
        }
        result = DoWaitForOverlapStep().run(state, profiles=[])
        assert result.outcome == "failure"
        assert state["wait_for_overlap_outcome"] == "any-fail"
        results = state["wait_for_overlap_results"]
        assert results[0]["status"] == "failed"

    def test_timeout_returns_infra_failure(
        self, db, tmp_path, monkeypatch,
    ) -> None:
        _patch_db(monkeypatch, tmp_path)
        _seed_run_with_paths(
            db, run_id="stuck", status="running",
            paths=["src/foo.py"],
        )

        from gameplan.steps.do_wait_for_overlap import DoWaitForOverlapStep
        state: dict[str, Any] = {
            "wait_for_overlap_project": "example/project",
            "wait_for_overlap_globs": ["src/foo.py"],
            "wait_for_overlap_timeout_seconds": 0.3,
            "wait_for_overlap_poll_interval_seconds": 0.05,
        }
        result = DoWaitForOverlapStep().run(state, profiles=[])
        assert result.outcome == "infra-failure"
        assert state["wait_for_overlap_outcome"] == "timeout"
        results = state["wait_for_overlap_results"]
        assert results[0]["run_id"] == "stuck"

    def test_needs_human_treated_as_failure_by_default(
        self, db, tmp_path, monkeypatch,
    ) -> None:
        """Default fail_statuses includes needs_human, so a halted
        sibling counts as failure (mirrors do_wait_for_related).
        Override wait_for_overlap_fail_statuses to omit it for
        plans where halts are intentional terminators.
        """
        import threading
        import time as _time
        _patch_db(monkeypatch, tmp_path)
        _seed_run_with_paths(
            db, run_id="halter", status="running",
            paths=["src/foo.py"],
        )

        def halt():
            _time.sleep(0.1)
            db.update_run(
                "halter", status="needs_human",
                ended_at=datetime.now(timezone.utc),
            )

        threading.Thread(target=halt, daemon=True).start()

        from gameplan.steps.do_wait_for_overlap import DoWaitForOverlapStep
        state: dict[str, Any] = {
            "wait_for_overlap_project": "example/project",
            "wait_for_overlap_globs": ["src/foo.py"],
            "wait_for_overlap_timeout_seconds": 5,
            "wait_for_overlap_poll_interval_seconds": 0.05,
        }
        result = DoWaitForOverlapStep().run(state, profiles=[])
        assert result.outcome == "failure"


# ---------------------------------------------------------------------
# Self-exclusion
# ---------------------------------------------------------------------


class TestSelfExclusion:
    """Without include_self, the step never waits on its own run_id."""

    def test_excludes_self(self, db, tmp_path, monkeypatch) -> None:
        _patch_db(monkeypatch, tmp_path)
        _seed_run_with_paths(
            db, run_id="self-run", status="running",
            paths=["src/foo.py"],
        )

        from gameplan.steps.do_wait_for_overlap import DoWaitForOverlapStep
        state: dict[str, Any] = {
            "wait_for_overlap_project": "example/project",
            "wait_for_overlap_globs": ["src/foo.py"],
            "wait_for_overlap_timeout_seconds": 0.5,
            "wait_for_overlap_poll_interval_seconds": 0.05,
            "run_id": "self-run",
        }
        result = DoWaitForOverlapStep().run(state, profiles=[])
        # Self excluded → success immediately.
        assert result.outcome == "success"

    def test_include_self_waits_on_self(
        self, db, tmp_path, monkeypatch,
    ) -> None:
        _patch_db(monkeypatch, tmp_path)
        _seed_run_with_paths(
            db, run_id="self-run", status="running",
            paths=["src/foo.py"],
        )

        from gameplan.steps.do_wait_for_overlap import DoWaitForOverlapStep
        state: dict[str, Any] = {
            "wait_for_overlap_project": "example/project",
            "wait_for_overlap_globs": ["src/foo.py"],
            "wait_for_overlap_timeout_seconds": 0.3,
            "wait_for_overlap_poll_interval_seconds": 0.05,
            "run_id": "self-run",
            "wait_for_overlap_include_self": True,
        }
        result = DoWaitForOverlapStep().run(state, profiles=[])
        assert result.outcome == "infra-failure"
        results = state["wait_for_overlap_results"]
        assert results[0]["run_id"] == "self-run"


# ---------------------------------------------------------------------
# step_info integration
# ---------------------------------------------------------------------


class TestStepInfo:
    def test_parameters_listed(self) -> None:
        from gameplan.step_info import step_info
        info = step_info("do_wait_for_overlap")
        for key in (
            "wait_for_overlap_project", "wait_for_overlap_include_self",
            "wait_for_overlap_globs", "wait_for_overlap_target_statuses",
            "wait_for_overlap_fail_statuses",
            "wait_for_overlap_timeout_seconds",
            "wait_for_overlap_poll_interval_seconds",
            "wait_for_overlap_min_started_at",
        ):
            assert key in info.parameters, f"missing parameter {key}"
