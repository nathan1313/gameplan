"""SQLite schema migrations — issue #151.

Until #151 the schema lived in a single `_SCHEMA` blob in
`core/sqlite.py`. New columns or tables silently failed for
operators who had an existing `state.db` because `CREATE TABLE
IF NOT EXISTS` does not backfill missing columns.

## Design

- `MIGRATIONS` is an ordered list. Index 0 is the v1 baseline.
- Each entry: `(version, name, sql_statements)`.
- `_apply_migrations(conn)` reads `PRAGMA user_version`, runs any
  migrations with `version > user_version` in order, then bumps
  `user_version` to the head.
- `user_version` is an integer SQLite gives us for free — no schema
  table needed, no row contention, atomic via the connection.
- Migrations are idempotent in spirit (use `ALTER TABLE ADD COLUMN`
  inside a `try/except` for re-runs) but the version gate makes
  re-runs impossible anyway.

## Adding a migration

1. Append `(NEW_VERSION, "short_name", [sql])` to MIGRATIONS.
2. Bump `CURRENT_VERSION` constant.
3. Add a test that opens an old-version DB fixture and verifies
   the new column/table is present after init.

## Pre-#151 databases

`PRAGMA user_version` returns 0 on databases created before this
change shipped. The v1 migration baseline recreates the existing
schema using `CREATE TABLE IF NOT EXISTS` so the upgrade is
seamless — operators see no behavior change.
"""
from __future__ import annotations

import sqlite3
from typing import Iterator, List, Tuple


# Ordered list. The tuple index is informational — the version
# number is the source of truth for upgrade order. Never reorder;
# only append.
MIGRATIONS: List[Tuple[int, str, List[str]]] = [
    (
        1,
        "baseline_schema",
        [
            """CREATE TABLE IF NOT EXISTS runs (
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
            )""",
            "CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status, started_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_runs_project ON runs(project, started_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_runs_ticket ON runs(project, ticket_id)",
            """CREATE TABLE IF NOT EXISTS cost_ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                profile TEXT NOT NULL,
                model TEXT,
                amount_usd REAL NOT NULL,
                ts TEXT NOT NULL,
                FOREIGN KEY(run_id) REFERENCES runs(run_id)
            )""",
            "CREATE INDEX IF NOT EXISTS idx_cost_ledger_run ON cost_ledger(run_id)",
            "CREATE INDEX IF NOT EXISTS idx_cost_ledger_ts ON cost_ledger(ts)",
            """CREATE TABLE IF NOT EXISTS step_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                step_id TEXT NOT NULL,
                attempt INTEGER NOT NULL,
                outcome TEXT,
                summary TEXT,
                branch TEXT,
                raw_output TEXT,
                cost_usd REAL DEFAULT 0,
                ts TEXT NOT NULL,
                FOREIGN KEY(run_id) REFERENCES runs(run_id)
            )""",
            "CREATE INDEX IF NOT EXISTS idx_step_results_run ON step_results(run_id, step_id)",
        ],
    ),
    # Future migrations go here. Example shape (do NOT uncomment, this
    # is just a template for the next person who needs to add a column):
    #
    # v2 — notes table for do_remember (long-term memory write).
    # Notes are key/value/dimension-tagged strings the operator
    # can write from a plan YAML. do_recall_prior_runs reads runs;
    # do_remember writes notes. They're intentionally separate
    # because notes are operator-curated and don't need to live
    # with the run's mechanical history.
    (
        2,
        "notes_table_for_do_remember",
        [
            # Notes are scoped to (project, key) with optional
            # ticket_id for ticket-level granularity. The tags column
            # is a comma-separated string — not normalized because
            # operators query by exact-match on tags.
            '''CREATE TABLE IF NOT EXISTS notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT,
                project TEXT NOT NULL,
                ticket_id INTEGER,
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                tags TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(run_id) REFERENCES runs(run_id)
            )''',
            "CREATE INDEX IF NOT EXISTS idx_notes_project ON notes(project, key)",
            "CREATE INDEX IF NOT EXISTS idx_notes_ticket ON notes(project, ticket_id, key)",
            "CREATE INDEX IF NOT EXISTS idx_notes_key ON notes(key)",
        ],
    ),
    (
        3,
        "runs_file_paths_for_do_get_run_files",
        [
            "ALTER TABLE runs ADD COLUMN file_paths TEXT",
        ],
    ),
]


def current_version() -> int:
    """Returns the highest version in MIGRATIONS, or 0 if empty."""
    if not MIGRATIONS:
        return 0
    return max(version for version, _name, _sql in MIGRATIONS)


def _read_user_version(conn: sqlite3.Connection) -> int:
    """Reads PRAGMA user_version. Defaults to 0 for pre-#151 DBs."""
    row = conn.execute("PRAGMA user_version").fetchone()
    return int(row[0]) if row and row[0] is not None else 0


def _set_user_version(conn: sqlite3.Connection, version: int) -> None:
    """Sets PRAGMA user_version. SQLite parses this as an integer."""
    conn.execute(f"PRAGMA user_version = {int(version)}")


def apply_pending_migrations(conn: sqlite3.Connection) -> List[Tuple[int, str]]:
    """Apply any migrations newer than the connection's user_version.

    Returns the list of `(version, name)` migrations that were applied
    in this call. Returns `[]` if the schema is already current.

    Idempotent: running twice is a no-op the second time.

    H2 (#169): each migration's DDL is wrapped in `BEGIN IMMEDIATE`
    so that a partial failure rolls ALL of the migration's statements
    back instead of leaving the schema half-applied. `user_version`
    is bumped inside the same transaction, AFTER all DDL succeeds —
    if any statement raises, the transaction aborts and the DB stays
    pinned at the previous version. On the next startup, the
    operator can fix the bad SQL and re-run; the previous version
    is still intact.

    Idempotency requirement: every migration statement MUST be
    idempotent (use `IF NOT EXISTS` / `IF EXISTS` / guarded ALTER)
    so that a half-applied migration whose `user_version` somehow
    got bumped does not corrupt the schema on the next run.
    See: https://www.sqlite.org/lang_transaction.html
    """
    current = _read_user_version(conn)
    target = current_version()
    if current >= target:
        return []

    # Apply in order. Each migration's SQL is a list — typically
    # CREATE statements + index DDL. Wrap each migration in its
    # own transaction so a failure mid-migration rolls back cleanly.
    applied: List[Tuple[int, str]] = []
    pending = sorted(
        (m for m in MIGRATIONS if m[0] > current),
        key=lambda m: m[0],
    )
    for version, name, statements in pending:
        # BEGIN IMMEDIATE acquires the write lock up-front, so
        # concurrent writers can't slip a DDL in mid-migration.
        # See: https://www.sqlite.org/lang_transaction.html
        conn.execute("BEGIN IMMEDIATE")
        try:
            for stmt in statements:
                conn.execute(stmt)
            # Bump user_version only after all DDL succeeded. If
            # any statement raises, the except branch rolls back
            # the entire migration (DDL + version bump) and the
            # caller sees the exception.
            _set_user_version(conn, version)
            conn.execute("COMMIT")
            applied.append((version, name))
        except Exception:
            # ROLLBACK undoes every DDL statement in this migration
            # plus the failed user_version write. The DB returns to
            # its pre-migration state.
            try:
                conn.execute("ROLLBACK")
            except sqlite3.DatabaseError:
                # Connection may be unusable if the rollback itself
                # failed; let the caller re-open.
                pass
            raise

    return applied


def migration_diagnostics(db_path) -> dict:
    """Returns a dict describing the current migration state — useful
    for `gameplan doctor` (issue #153) and tests.

    Not a public API for production code yet; kept simple on purpose.
    """
    conn = sqlite3.connect(str(db_path))
    try:
        user_version = _read_user_version(conn)
        target = current_version()
        return {
            "user_version": user_version,
            "target_version": target,
            "current": user_version >= target,
            "pending": [
                {"version": v, "name": n}
                for v, n, _ in MIGRATIONS
                if v > user_version
            ],
        }
    finally:
        conn.close()
