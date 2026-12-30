"""Tests for do_get_run_files step + GameplanDB file_paths helpers.

The step reads file_paths from a run row in state.db and
exposes the list to downstream steps. The DB layer JSON-encodes
the list on write and decodes on read.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from gameplan.core.sqlite import GameplanDB


@pytest.fixture
def db(tmp_path: Path) -> GameplanDB:
    return GameplanDB(db_path=tmp_path / "state.db")


def _seed_run(
    db: GameplanDB,
    *,
    run_id: str,
    project: str = "example/project",
    ticket_id: int = 42,
    status: str = "completed",
) -> None:
    db.insert_run(
        run_id=run_id,
        ticket_id=ticket_id,
        project=project,
        status="running",
        started_at=datetime.now(timezone.utc),
        plan_name="triage",
    )
    db.update_run(
        run_id,
        status=status,
        ended_at=datetime.now(timezone.utc),
    )


# ---------------------------------------------------------------------
# DB layer tests
# ---------------------------------------------------------------------


class TestFilePathsColumn:
    """v3 migration adds runs.file_paths (TEXT, JSON-encoded list).
    Round-trip: write list[str], read back as list[str].
    """

    def test_v3_migration_adds_column(self, db: GameplanDB) -> None:
        from gameplan.core.migrations import current_version
        assert current_version() >= 3
        with db._conn() as conn:
            cols = [row[1] for row in conn.execute("PRAGMA table_info(runs)").fetchall()]
        assert "file_paths" in cols

    def test_update_run_with_file_paths(self, db: GameplanDB) -> None:
        _seed_run(db, run_id="r1")
        db.update_run(
            "r1",
            status="completed",
            file_paths=["src/foo.py", "src/bar.py", "tests/test_foo.py"],
        )
        rec = db.get_run("r1")
        assert rec is not None
        assert rec.file_paths == ["src/foo.py", "src/bar.py", "tests/test_foo.py"]

    def test_update_run_with_empty_list(self, db: GameplanDB) -> None:
        """Empty list serialises as '[]', not NULL — distinguishes
        'coder ran with no changes' from 'file_paths not set yet'.
        """
        _seed_run(db, run_id="r1")
        db.update_run("r1", status="completed", file_paths=[])
        rec = db.get_run("r1")
        assert rec is not None
        assert rec.file_paths == []

    def test_update_run_without_file_paths_leaves_column_none(self, db: GameplanDB) -> None:
        _seed_run(db, run_id="r1")
        rec = db.get_run("r1")
        assert rec is not None
        assert rec.file_paths is None

    def test_get_run_handles_unparseable_json(self, db: GameplanDB) -> None:
        """If file_paths ends up unparseable (e.g. operator hand-edited
        the DB), get_run returns None rather than crashing.
        """
        _seed_run(db, run_id="r1")
        # Force a bad value via raw SQL.
        with db._conn() as conn:
            conn.execute(
                "UPDATE runs SET file_paths = ? WHERE run_id = ?",
                ("not-valid-json{", "r1"),
            )
        rec = db.get_run("r1")
        assert rec is not None
        assert rec.file_paths is None

    def test_list_runs_deserializes_file_paths(self, db: GameplanDB) -> None:
        _seed_run(db, run_id="r1")
        _seed_run(db, run_id="r2", ticket_id=43)
        db.update_run("r1", status="completed", file_paths=["a.py"])
        db.update_run("r2", status="completed", file_paths=["b.py", "c.py"])
        runs = db.list_runs(project="example/project")
        by_id = {r.run_id: r for r in runs}
        assert by_id["r1"].file_paths == ["a.py"]
        assert by_id["r2"].file_paths == ["b.py", "c.py"]


class TestListRecentRunFilePaths:
    """Used by do_wait_for_overlap (#175) to fetch sibling file_paths."""

    def test_returns_recent_runs_with_paths(self, db: GameplanDB) -> None:
        _seed_run(db, run_id="r1")
        _seed_run(db, run_id="r2", ticket_id=43)
        db.update_run("r1", status="completed", file_paths=["src/foo.py"])
        db.update_run("r2", status="completed", file_paths=["src/bar.py"])
        out = db.list_recent_run_file_paths(project="example/project")
        assert len(out) == 2
        # Newest-first.
        run_ids = [r for r, _ in out]
        assert "r2" in run_ids
        assert "r1" in run_ids

    def test_excludes_runs_without_file_paths(self, db: GameplanDB) -> None:
        _seed_run(db, run_id="r1")
        _seed_run(db, run_id="r2", ticket_id=43)
        db.update_run("r2", status="completed", file_paths=["src/bar.py"])
        out = db.list_recent_run_file_paths(project="example/project")
        assert len(out) == 1
        assert out[0][0] == "r2"

    def test_project_filter(self, db: GameplanDB) -> None:
        _seed_run(db, run_id="r1", project="example/project")
        _seed_run(db, run_id="r2", project="other/repo", ticket_id=43)
        db.update_run("r1", status="completed", file_paths=["a.py"])
        db.update_run("r2", status="completed", file_paths=["b.py"])
        out = db.list_recent_run_file_paths(project="example/project")
        assert len(out) == 1
        assert out[0][0] == "r1"

    def test_since_filter(self, db: GameplanDB) -> None:
        old = datetime.now(timezone.utc) - timedelta(hours=2)
        new = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.insert_run(
            run_id="old", ticket_id=42, project="example/project",
            status="running", started_at=old, plan_name="triage",
        )
        db.insert_run(
            run_id="new", ticket_id=43, project="example/project",
            status="running", started_at=new, plan_name="triage",
        )
        db.update_run("old", status="completed", file_paths=["old.py"])
        db.update_run("new", status="completed", file_paths=["new.py"])
        out = db.list_recent_run_file_paths(
            project="example/project",
            since=datetime.now(timezone.utc) - timedelta(hours=1),
        )
        run_ids = [r for r, _ in out]
        assert "new" in run_ids
        assert "old" not in run_ids


# ---------------------------------------------------------------------
# Step tests
# ---------------------------------------------------------------------


class TestDoGetRunFiles:
    """The step reads file_paths from a run row and writes state."""

    def test_missing_run_id_is_failure(self, db: GameplanDB, tmp_path, monkeypatch) -> None:
        import gameplan.core.sqlite as sqlite_mod
        monkeypatch.setattr(sqlite_mod, "DEFAULT_DB_PATH", tmp_path / "state.db")

        from gameplan.steps.do_get_run_files import DoGetRunFilesStep
        state: dict = {}  # no run_id, no get_run_files_run_id
        result = DoGetRunFilesStep().run(state, profiles=[])
        assert result.outcome == "failure"
        assert "run_id" in result.data["summary"]

    def test_unknown_run_id_uses_fallback(self, db: GameplanDB, tmp_path, monkeypatch) -> None:
        import gameplan.core.sqlite as sqlite_mod
        monkeypatch.setattr(sqlite_mod, "DEFAULT_DB_PATH", tmp_path / "state.db")

        from gameplan.steps.do_get_run_files import DoGetRunFilesStep
        state: dict = {
            "get_run_files_run_id": "nonexistent-run",
            "get_run_files_fallback": ["fallback.py"],
        }
        result = DoGetRunFilesStep().run(state, profiles=[])
        assert result.outcome == "success"
        assert state["file_paths"] == ["fallback.py"]
        assert state["file_paths_source_run_id"] == "nonexistent-run"

    def test_reads_own_run_id_when_no_target(self, db: GameplanDB, tmp_path, monkeypatch) -> None:
        import gameplan.core.sqlite as sqlite_mod
        monkeypatch.setattr(sqlite_mod, "DEFAULT_DB_PATH", tmp_path / "state.db")

        _seed_run(db, run_id="my-run")
        db.update_run("my-run", status="completed",
                      file_paths=["src/main.py", "src/util.py"])

        from gameplan.steps.do_get_run_files import DoGetRunFilesStep
        state: dict = {"run_id": "my-run"}
        result = DoGetRunFilesStep().run(state, profiles=[])
        assert result.outcome == "success"
        assert state["file_paths"] == ["src/main.py", "src/util.py"]
        assert state["file_paths_source_run_id"] == "my-run"

    def test_explicit_run_id_overrides_state_run_id(
        self, db: GameplanDB, tmp_path, monkeypatch,
    ) -> None:
        import gameplan.core.sqlite as sqlite_mod
        monkeypatch.setattr(sqlite_mod, "DEFAULT_DB_PATH", tmp_path / "state.db")

        _seed_run(db, run_id="target-run", ticket_id=43)
        _seed_run(db, run_id="self-run", ticket_id=44)
        db.update_run("target-run", status="completed", file_paths=["target.py"])
        db.update_run("self-run", status="completed", file_paths=["self.py"])

        from gameplan.steps.do_get_run_files import DoGetRunFilesStep
        state: dict = {"run_id": "self-run", "get_run_files_run_id": "target-run"}
        result = DoGetRunFilesStep().run(state, profiles=[])
        assert result.outcome == "success"
        assert state["file_paths"] == ["target.py"]

    def test_run_without_file_paths_uses_fallback(
        self, db: GameplanDB, tmp_path, monkeypatch,
    ) -> None:
        import gameplan.core.sqlite as sqlite_mod
        monkeypatch.setattr(sqlite_mod, "DEFAULT_DB_PATH", tmp_path / "state.db")

        _seed_run(db, run_id="r1")
        # No update_run with file_paths.

        from gameplan.steps.do_get_run_files import DoGetRunFilesStep
        state: dict = {
            "run_id": "r1",
            "get_run_files_fallback": [],
        }
        result = DoGetRunFilesStep().run(state, profiles=[])
        assert result.outcome == "success"
        assert state["file_paths"] == []

    def test_invalid_fallback_type_is_failure(
        self, db: GameplanDB, tmp_path, monkeypatch,
    ) -> None:
        import gameplan.core.sqlite as sqlite_mod
        monkeypatch.setattr(sqlite_mod, "DEFAULT_DB_PATH", tmp_path / "state.db")

        _seed_run(db, run_id="r1")

        from gameplan.steps.do_get_run_files import DoGetRunFilesStep
        state: dict = {
            "run_id": "r1",
            "get_run_files_fallback": "not-a-list",
        }
        result = DoGetRunFilesStep().run(state, profiles=[])
        assert result.outcome == "failure"
        assert "fallback" in result.data["summary"]
