"""H2 (#169): migration partial-failure rolls back cleanly.

Before the fix, each migration was a sequence of un-transaction-wrapped
DDL statements — SQLite auto-commits each one. If statement N raised,
statements 1..N-1 were already committed and `user_version` was still
at the old value. Next startup re-ran the migration; non-idempotent DDL
(e.g. `ALTER TABLE ADD COLUMN`) errored with "duplicate column name",
leaving the DB stuck at `user_version < target` forever.

After the fix, each migration is wrapped in `BEGIN IMMEDIATE; ...;
COMMIT;`. A failure mid-migration rolls back ALL DDL plus the
`user_version` bump. The DB returns to its pre-migration state and
the operator can fix the bad SQL and retry.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from gameplan.core.migrations import (
    MIGRATIONS,
    apply_pending_migrations,
    _read_user_version,
    current_version,
)
from gameplan.core.sqlite import GameplanDB


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,),
    ).fetchone()
    return row is not None


def _index_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
        (name,),
    ).fetchone()
    return row is not None


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "h2.db"


def test_migration_with_failing_second_statement_rolls_back(db_path: Path) -> None:
    """A 3-statement migration where the 2nd raises must:

    1. Leave `user_version` at the OLD value (1, not 2).
    2. Leave NO trace of the 2nd or 3rd statement on disk
       (no half-created table from stmt 2, no index from stmt 3).
    3. Re-raise the underlying exception so the caller sees the error.
    4. After the operator fixes the migration and re-runs, both
       stmt 1's effect AND stmt 2 + 3's effects land atomically.
    """
    # Establish v1 (the real baseline).
    GameplanDB(db_path)

    # Append a v2 migration where the 2nd statement is invalid SQL.
    # stmt 1: a benign table CREATE (would normally succeed)
    # stmt 2: invalid — references a non-existent table in ALTER
    # stmt 3: another benign CREATE INDEX
    v2_sql = [
        "CREATE TABLE IF NOT EXISTS _h2_probe (id INTEGER PRIMARY KEY)",
        "ALTER TABLE definitely_not_a_table ADD COLUMN oops TEXT",
        "CREATE INDEX IF NOT EXISTS idx_h2_probe ON _h2_probe(id)",
    ]
    saved = MIGRATIONS.copy()
    try:
        MIGRATIONS.append((99, "h2_partial_failure", v2_sql))
        target_after_append = current_version()
        assert target_after_append == 99

        conn = sqlite3.connect(str(db_path))
        try:
            with pytest.raises(sqlite3.OperationalError):
                apply_pending_migrations(conn)

            # user_version MUST stay at 1 — the failure rolled back
            # the version write along with the DDL.
            assert _read_user_version(conn) == 3
            # stmt 1's CREATE was rolled back too — the probe table
            # should NOT exist (no half-applied state).
            assert _table_exists(conn, "_h2_probe") is False
            # stmt 3's index obviously not present.
            assert _index_exists(conn, "idx_h2_probe") is False
        finally:
            conn.close()
    finally:
        MIGRATIONS[:] = saved


def test_migration_recovers_after_operator_fixes_sql(db_path: Path) -> None:
    """After a failed migration, fixing the SQL and re-running applies
    the migration successfully (proving the DB is not stuck).
    """
    GameplanDB(db_path)

    # First attempt: 2nd statement invalid.
    bad_sql = [
        "CREATE TABLE IF NOT EXISTS _h2_fix_probe (id INTEGER PRIMARY KEY)",
        "ALTER TABLE definitely_not_a_table ADD COLUMN oops TEXT",
    ]
    saved = MIGRATIONS.copy()
    try:
        # Try the bad version — expect failure, version stays at 1.
        MIGRATIONS.append((99, "h2_bad_version", bad_sql))
        conn = sqlite3.connect(str(db_path))
        try:
            with pytest.raises(sqlite3.OperationalError):
                apply_pending_migrations(conn)
            assert _read_user_version(conn) == 3
        finally:
            conn.close()

        # Now replace with the fixed version and re-run. Should
        # succeed; user_version moves to 2; the probe table exists.
        MIGRATIONS[:] = saved  # restore real list
        fixed_sql = [
            "CREATE TABLE IF NOT EXISTS _h2_fix_probe (id INTEGER PRIMARY KEY)",
            "CREATE INDEX IF NOT EXISTS idx_h2_fix_probe ON _h2_fix_probe(id)",
        ]
        MIGRATIONS.append((99, "h2_fixed_version", fixed_sql))
        conn = sqlite3.connect(str(db_path))
        try:
            applied = apply_pending_migrations(conn)
            assert [v for v, _ in applied] == [99]
            assert _read_user_version(conn) == 99
            assert _table_exists(conn, "_h2_fix_probe") is True
            assert _index_exists(conn, "idx_h2_fix_probe") is True
        finally:
            conn.close()
    finally:
        MIGRATIONS[:] = saved


def test_successful_migration_still_works(db_path: Path) -> None:
    """The transaction-wrap change must not break the happy path."""
    GameplanDB(db_path)
    v2_sql = [
        "CREATE TABLE IF NOT EXISTS _h2_happy (id INTEGER PRIMARY KEY)",
        "CREATE INDEX IF NOT EXISTS idx_h2_happy ON _h2_happy(id)",
    ]
    saved = MIGRATIONS.copy()
    try:
        MIGRATIONS.append((99, "h2_happy", v2_sql))
        conn = sqlite3.connect(str(db_path))
        try:
            applied = apply_pending_migrations(conn)
            assert [v for v, _ in applied] == [99]
            assert _read_user_version(conn) == 99
            assert _table_exists(conn, "_h2_happy") is True
        finally:
            conn.close()
    finally:
        MIGRATIONS[:] = saved


def test_failed_migration_does_not_corrupt_previous_migration(db_path: Path) -> None:
    """When v2 fails, the v1 baseline state (runs/cost_ledger/step_results)
    must remain exactly as it was — no contamination from the failed v2.
    """
    GameplanDB(db_path)
    bad_sql = [
        "CREATE TABLE IF NOT EXISTS _h2_nothing (x INTEGER)",
        "GARBAGE SQL STATEMENT THAT WILL FAIL",
    ]
    saved = MIGRATIONS.copy()
    try:
        MIGRATIONS.append((99, "h2_v2_corrupts_v1", bad_sql))
        conn = sqlite3.connect(str(db_path))
        try:
            with pytest.raises(sqlite3.OperationalError):
                apply_pending_migrations(conn)
            # v1 baseline tables must still exist.
            assert _table_exists(conn, "runs") is True
            assert _table_exists(conn, "cost_ledger") is True
            assert _table_exists(conn, "step_results") is True
            # And the bogus v2 table must NOT exist.
            assert _table_exists(conn, "_h2_nothing") is False
            # user_version stayed at 2 (real v2 already applied by
            # GameplanDB() above; the bogus v99 didn't run).
            assert _read_user_version(conn) == 3
        finally:
            conn.close()
    finally:
        MIGRATIONS[:] = saved


def test_re_applying_v1_to_failed_db_is_noop(db_path: Path) -> None:
    """A failed v2 leaves the DB at v1; running again with v1 only
    (e.g. the operator temporarily reverted code) is a clean no-op.
    """
    GameplanDB(db_path)
    bad_sql = [
        "CREATE TABLE IF NOT EXISTS _h2_revert (x INTEGER)",
        "ALSO GARBAGE",
    ]
    saved = MIGRATIONS.copy()
    try:
        MIGRATIONS.append((99, "h2_revert_check", bad_sql))
        conn = sqlite3.connect(str(db_path))
        try:
            with pytest.raises(sqlite3.OperationalError):
                apply_pending_migrations(conn)
        finally:
            conn.close()
        # Operator reverts code (MIGRATIONS now has only v1 and the
        # real v2 — the bogus v99 entry is gone).
        MIGRATIONS[:] = [m for m in saved if m[0] <= 2]
        conn = sqlite3.connect(str(db_path))
        try:
            applied = apply_pending_migrations(conn)
            assert applied == []
            # user_version is at 2 (real v2 applied earlier in the test),
            # the bogus v99 was rolled back so no further migrations run.
            assert _read_user_version(conn) == 3
        finally:
            conn.close()
    finally:
        MIGRATIONS[:] = saved