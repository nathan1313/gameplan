"""Tests for the schema migration system — issue #151.

Verifies:

1. Fresh DB → applies v1 baseline → user_version == 1.
2. Pre-#151 DB (user_version == 0) → applies v1 → reaches v1.
3. Already-current DB → no migrations applied.
4. A migration that adds a column applies incrementally (simulated
   by writing a v2 migration into the MIGRATIONS list at runtime
   and re-opening).
5. The `migration_diagnostics()` helper reports the right state.
"""
import sqlite3
from pathlib import Path

import pytest

from gameplan.core.migrations import (
    MIGRATIONS,
    apply_pending_migrations,
    current_version,
    migration_diagnostics,
)
from gameplan.core.sqlite import GameplanDB


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "test.db"


def _make_pre_v151_db(db_path: Path) -> None:
    """Hand-craft a v0 (pre-#151) DB. Schema matches what
    `_SCHEMA` would have produced before #151 shipped."""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript("""
            CREATE TABLE runs (
                run_id TEXT PRIMARY KEY,
                ticket_id INTEGER NOT NULL,
                project TEXT NOT NULL,
                plan_name TEXT,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                branch TEXT,
                pr_url TEXT,
                cost_usd REAL DEFAULT 0,
                error TEXT
            );
            CREATE INDEX idx_runs_status ON runs(status, started_at DESC);
        """)
        conn.commit()
    finally:
        conn.close()


def test_fresh_db_applies_v1_baseline(db_path: Path) -> None:
    """No pre-existing DB → v1 baseline + v2 notes-table both run, user_version=2."""
    conn = sqlite3.connect(str(db_path))
    try:
        applied = apply_pending_migrations(conn)
        assert [v for v, _ in applied] == [1, 2, 3]
        row = conn.execute("PRAGMA user_version").fetchone()
        assert row[0] == 3
    finally:
        conn.close()


def test_pre_v151_db_upgrades_to_v1(db_path: Path) -> None:
    """Pre-#151 DB with a runs table but no user_version set
    upgrades to v1, the runs table gains the cost_ledger + step_results."""
    _make_pre_v151_db(db_path)
    conn = sqlite3.connect(str(db_path))
    try:
        # Pre-condition: user_version is 0 (PRAGMA default).
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
        applied = apply_pending_migrations(conn)
        assert [v for v, _ in applied] == [1, 2, 3]
        # Now: user_version is 2 (v1 baseline + v2 notes table).
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert {"runs", "cost_ledger", "step_results", "notes"}.issubset(tables)
    finally:
        conn.close()


def test_already_current_db_no_op(db_path: Path) -> None:
    """Re-running migrations on an up-to-date DB returns []."""
    GameplanDB(db_path)  # apply v1
    conn = sqlite3.connect(str(db_path))
    try:
        applied = apply_pending_migrations(conn)
        assert applied == []
    finally:
        conn.close()


def test_v2_migration_applies_incrementally(db_path: Path, monkeypatch) -> None:
    """Adding a v2 migration at runtime picks it up on next init."""
    # Establish v1.
    db = GameplanDB(db_path)
    db.close()

    # Now simulate the next person adding a v2 migration.
    v2_sql = ["ALTER TABLE runs ADD COLUMN command_line TEXT"]
    saved_migrations = MIGRATIONS.copy()
    saved_target = current_version()
    try:
        # Use version 99 to avoid colliding with the real v2.
        MIGRATIONS.append((99, "add_runs_command_line", v2_sql))
        # Re-open → should apply v99 only (real v2 already applied
        # by the GameplanDB() call above).
        conn = sqlite3.connect(str(db_path))
        try:
            applied = apply_pending_migrations(conn)
            assert [v for v, _ in applied] == [99]
            assert conn.execute("PRAGMA user_version").fetchone()[0] == 99
            # The new column is queryable.
            cols = {
                row[1]
                for row in conn.execute("PRAGMA table_info(runs)").fetchall()
            }
            assert "command_line" in cols
        finally:
            conn.close()
    finally:
        # Restore MIGRATIONS to its real value so subsequent tests
        # don't see the runtime append.
        MIGRATIONS[:] = saved_migrations
        # Sanity: current_version() returns the real value.
        assert current_version() == saved_target


def test_gameplan_db_init_picks_up_v1(db_path: Path) -> None:
    """High-level: instantiating GameplanDB on a fresh path runs v1."""
    GameplanDB(db_path)
    diagnostics = migration_diagnostics(db_path)
    assert diagnostics["user_version"] == diagnostics["target_version"]
    assert diagnostics["current"] is True
    assert diagnostics["pending"] == []


def test_diagnostics_reports_pending(db_path: Path, monkeypatch) -> None:
    """diagnostics() reports pending migrations when DB is behind."""
    GameplanDB(db_path)  # at v1
    # Pretend v2 exists but isn't applied by manually editing user_version
    v2_sql = ["ALTER TABLE runs ADD COLUMN dry_run_at TEXT"]
    saved = MIGRATIONS.copy()
    try:
        # Use version 99 to avoid colliding with the real v3 (v2 added
        # the notes table; v3 added the runs.file_paths column).
        MIGRATIONS.append((99, "test_dry_run_at", v2_sql))
        diag = migration_diagnostics(db_path)
        assert diag["user_version"] == 3  # real v3 is now applied
        assert diag["target_version"] == 99
        assert diag["current"] is False
        assert any(p["name"] == "test_dry_run_at" for p in diag["pending"])
    finally:
        MIGRATIONS[:] = saved


def test_apply_pending_no_op_when_no_migrations_defined(db_path: Path, monkeypatch) -> None:
    """An empty MIGRATIONS list is a no-op (returns [])."""
    saved = MIGRATIONS.copy()
    try:
        MIGRATIONS.clear()
        conn = sqlite3.connect(str(db_path))
        try:
            assert apply_pending_migrations(conn) == []
            assert current_version() == 0
        finally:
            conn.close()
    finally:
        MIGRATIONS[:] = saved
