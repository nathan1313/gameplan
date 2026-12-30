"""Tests for do_remember step + the underlying notes table.

The step writes operator-curated notes to a new `notes` table in
state.db. Tests use a real temp-DB so the full migration path +
insert round-trip is exercised.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import pytest

from gameplan.core.sqlite import GameplanDB


# ---------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------


@pytest.fixture
def temp_db(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> GameplanDB:
    """Create a fresh state.db in a temp dir with v1 schema applied,
    then upgrade to v2 (notes table) via the migration system.

    We don't pre-create the notes table; we let apply_pending_migrations
    handle it. That way the test exercises the real migration path
    rather than a manually-set-up schema.
    """
    db_path = tmp_path / "state.db"
    # Initialize via GameplanDB so apply_pending_migrations runs.
    db = GameplanDB(db_path=db_path)
    # Patch the module-level DEFAULT_DB_PATH so any accidental
    # GameplanDB() with no args hits our temp DB.
    import gameplan.core.sqlite as sqlite_mod
    monkeypatch.setattr(sqlite_mod, "DEFAULT_DB_PATH", db_path)
    return db


def _seed_run(db: GameplanDB, run_id: str, ticket_id: int = 42, project: str = "a/b") -> None:
    """Insert a minimal run row so notes can FK-reference it."""
    db.insert_run(
        run_id=run_id,
        ticket_id=ticket_id,
        project=project,
        status="completed",
        started_at=datetime.now(timezone.utc),
        plan_name="test",
    )


# ---------------------------------------------------------------------
# Happy paths
# ---------------------------------------------------------------------


class TestRememberSuccess:
    """The step inserts a note row and returns success."""

    def test_persists_key_and_value(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_remember import DoRememberStep
        state: dict[str, Any] = {
            "remember_key": "owner_pref",
            "remember_value": "prefers draft PRs",
        }
        result = DoRememberStep().run(state, profiles=[])
        assert result.outcome == "success"
        notes = temp_db.list_notes(project="default", key="owner_pref")
        assert len(notes) == 1
        assert notes[0]["value"] == "prefers draft PRs"

    def test_writes_note_id_to_state(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_remember import DoRememberStep
        state: dict[str, Any] = {
            "remember_key": "k", "remember_value": "v",
        }
        DoRememberStep().run(state, profiles=[])
        assert "remember_note_id" in state
        assert isinstance(state["remember_note_id"], int)

    def test_summary_contains_key(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_remember import DoRememberStep
        state: dict[str, Any] = {
            "remember_key": "merge_conflict_pattern",
            "remember_value": "main always wins on schema.sql",
        }
        result = DoRememberStep().run(state, profiles=[])
        assert "merge_conflict_pattern" in result.data["summary"]


# ---------------------------------------------------------------------
# Tags
# ---------------------------------------------------------------------


class TestRememberTags:
    """Tags are an optional comma-separated filter."""

    def test_with_tags(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_remember import DoRememberStep
        DoRememberStep().run(
            {"remember_key": "k", "remember_value": "v",
             "remember_tags": "urgent, infra"},
            profiles=[],
        )
        notes = temp_db.list_notes(project="default", key="k")
        assert notes[0]["tags"] == "urgent, infra"

    def test_without_tags(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_remember import DoRememberStep
        DoRememberStep().run(
            {"remember_key": "k", "remember_value": "v"},
            profiles=[],
        )
        notes = temp_db.list_notes(project="default", key="k")
        assert notes[0]["tags"] is None

    def test_invalid_tags_type_is_failure(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_remember import DoRememberStep
        result = DoRememberStep().run(
            {"remember_key": "k", "remember_value": "v",
             "remember_tags": ["not", "a", "string"]},
            profiles=[],
        )
        assert result.outcome == "failure"


# ---------------------------------------------------------------------
# Project / ticket scoping
# ---------------------------------------------------------------------


class TestRememberScoping:
    """The note is scoped by (project, ticket_id, key)."""

    def test_explicit_project(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_remember import DoRememberStep
        DoRememberStep().run(
            {"remember_key": "k", "remember_value": "v",
             "remember_project": "foo/bar"},
            profiles=[],
        )
        notes = temp_db.list_notes(project="foo/bar", key="k")
        assert len(notes) == 1

    def test_explicit_ticket_id(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_remember import DoRememberStep
        DoRememberStep().run(
            {"remember_key": "k", "remember_value": "v",
             "remember_ticket_id": 99, "remember_project": "foo/bar"},
            profiles=[],
        )
        notes = temp_db.list_notes(project="foo/bar", ticket_id=99, key="k")
        assert len(notes) == 1
        assert notes[0]["ticket_id"] == 99

    def test_default_project_when_unset(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_remember import DoRememberStep
        DoRememberStep().run(
            {"remember_key": "k", "remember_value": "v"},
            profiles=[],
        )
        notes = temp_db.list_notes(project="default")
        assert len(notes) == 1


# ---------------------------------------------------------------------
# run_id FK relationship
# ---------------------------------------------------------------------


class TestRememberRunFK:
    """Optional run_id is stored when supplied. Foreign key is not
    enforced if the run doesn't exist (we don't want remember to fail
    just because of a stale run).
    """

    def test_with_existing_run_id(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_remember import DoRememberStep
        _seed_run(temp_db, run_id="abc123")
        DoRememberStep().run(
            {"remember_key": "k", "remember_value": "v",
             "remember_run_id": "abc123", "remember_project": "a/b"},
            profiles=[],
        )
        notes = temp_db.list_notes(project="a/b", key="k")
        assert notes[0]["run_id"] == "abc123"

    def test_without_run_id(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_remember import DoRememberStep
        DoRememberStep().run(
            {"remember_key": "k", "remember_value": "v"},
            profiles=[],
        )
        notes = temp_db.list_notes(project="default", key="k")
        assert notes[0]["run_id"] is None


# ---------------------------------------------------------------------
# Required-field validation
# ---------------------------------------------------------------------


class TestRememberValidation:
    """Missing required fields → failure (NOT infra-failure)."""

    def test_missing_key_is_failure(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_remember import DoRememberStep
        result = DoRememberStep().run(
            {"remember_value": "v"},
            profiles=[],
        )
        assert result.outcome == "failure"
        assert "remember_key" in result.data["summary"]

    def test_missing_value_is_failure(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_remember import DoRememberStep
        result = DoRememberStep().run(
            {"remember_key": "k"},
            profiles=[],
        )
        assert result.outcome == "failure"
        assert "remember_value" in result.data["summary"]

    def test_empty_key_is_failure(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_remember import DoRememberStep
        result = DoRememberStep().run(
            {"remember_key": "", "remember_value": "v"},
            profiles=[],
        )
        assert result.outcome == "failure"

    def test_empty_value_is_failure(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_remember import DoRememberStep
        result = DoRememberStep().run(
            {"remember_key": "k", "remember_value": ""},
            profiles=[],
        )
        assert result.outcome == "failure"

    def test_non_string_key_is_failure(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_remember import DoRememberStep
        result = DoRememberStep().run(
            {"remember_key": 12345, "remember_value": "v"},
            profiles=[],
        )
        assert result.outcome == "failure"

    def test_validation_failure_does_not_persist(self, temp_db: GameplanDB) -> None:
        """A failed validation must not leave a partial row."""
        from gameplan.steps.do_remember import DoRememberStep
        DoRememberStep().run(
            {"remember_value": "v"},
            profiles=[],
        )
        notes = temp_db.list_notes(project="default")
        assert notes == []


# ---------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------


class TestMigrationV2:
    """The notes table arrives via the migration system, not a
    CREATE TABLE in __init__. Catches the case where someone adds
    a CREATE TABLE in the wrong place.
    """

    def test_v1_db_gets_notes_table_on_init(self, tmp_path: Path) -> None:
        """Simulate an operator who had v0.3.0 (no notes table) and
        upgraded to v0.4.0. Their existing state.db has the v1
        schema; the notes table should appear after init.
        """
        db_path = tmp_path / "state.db"
        # Create a v1-only DB manually.
        conn = sqlite3.connect(str(db_path))
        conn.executescript("""
            CREATE TABLE runs (
                run_id TEXT PRIMARY KEY,
                ticket_id INTEGER NOT NULL,
                project TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                plan_name TEXT,
                ended_at TEXT,
                branch TEXT,
                pr_url TEXT,
                cost_usd REAL DEFAULT 0,
                error TEXT
            );
            CREATE TABLE step_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                step_id TEXT NOT NULL,
                attempt INTEGER NOT NULL,
                outcome TEXT,
                summary TEXT,
                branch TEXT,
                raw_output TEXT,
                cost_usd REAL DEFAULT 0,
                ts TEXT NOT NULL
            );
            CREATE TABLE cost_ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                profile TEXT NOT NULL,
                model TEXT,
                amount_usd REAL NOT NULL,
                ts TEXT NOT NULL
            );
            PRAGMA user_version = 1;
        """)
        conn.close()

        # Now construct GameplanDB — the migration should add notes.
        db = GameplanDB(db_path=db_path)
        # Verify the notes table exists by inserting a note directly.
        db.insert_note(
            run_id=None,
            project="a/b",
            ticket_id=42,
            key="upgrade_test",
            value="this row only exists if migration ran",
        )
        notes = db.list_notes(project="a/b", key="upgrade_test")
        assert len(notes) == 1


# ---------------------------------------------------------------------
# Step info integration
# ---------------------------------------------------------------------


class TestStepInfo:
    """The new state keys should appear in step info."""

    def test_parameters_listed(self) -> None:
        from gameplan.step_info import step_info
        info = step_info("do_remember")
        for key in (
            "remember_key", "remember_value", "remember_tags",
            "remember_ticket_id", "remember_run_id", "remember_project",
        ):
            assert key in info.parameters, f"missing parameter {key}"
