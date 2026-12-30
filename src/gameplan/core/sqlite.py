"""SQLite run-history + cost ledger.

Single-file SQLite at ~/.local/share/gameplan/state.db with WAL
mode for concurrent writer safety. Schema:
- runs(run_id PK, ticket_id, project, status, started_at, ended_at,
       branch, pr_url, cost_usd, error, plan_name)
- cost_ledger(id PK, run_id FK, profile, model, amount_usd, ts)

The runner calls insert_run / update_run / record_step_result on
each lifecycle event. cost_ledger entries are appended as profile
calls happen.

Concurrent access: SQLite's WAL mode allows multiple readers and
one writer simultaneously. Multiple gameplan instances on the same
machine can write concurrently without locking each other out.
"""

from __future__ import annotations

import json as _json
import logging
import sqlite3
import shutil
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator, Optional

log = logging.getLogger(__name__)


DEFAULT_DB_PATH = Path("~/.local/share/gameplan/state.db").expanduser()

# Schema lives in gameplan.core.migrations (issue #151). The full
# DDL is the v1 baseline migration there; new tables/columns are
# appended as v2, v3, ... See core/migrations.py for how to add one.


@dataclass
class RunRecord:
    run_id: str
    ticket_id: int
    project: str
    status: str
    started_at: str
    plan_name: Optional[str] = None
    ended_at: Optional[str] = None
    branch: Optional[str] = None
    pr_url: Optional[str] = None
    cost_usd: float = 0.0
    error: Optional[str] = None
    # #176: JSON-encoded list[str] of files touched by this run.
    # Populated by the coder step (or any other step that has the
    # diff handy) via update_run(file_paths=...).
    file_paths: Optional[str] = None


class GameplanDB:
    """SQLite-backed run history + cost ledger. Thread-safe via
    SQLite's WAL mode. Single-connection-per-thread (Python's sqlite3
    module is not thread-safe by default; we open a new connection
    per call, which is fine for our throughput).
    """

    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH):
        # Accept either string or Path. Default is ~/.local/share/gameplan/state.db
        # so this is shared across all projects by default.
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        # M11: enable FK enforcement so ON DELETE CASCADE in the
        # schema actually fires. SQLite defaults to OFF, which means
        # `delete_run` cascades explicitly today, but any future
        # schema relying on `ON DELETE CASCADE` would silently
        # NOT enforce.
        conn.execute("PRAGMA foreign_keys=ON")
        conn.row_factory = sqlite3.Row
        return conn

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        # #151: schema migrations. The old `_SCHEMA` blob used CREATE
        # TABLE IF NOT EXISTS, which silently no-ops when an operator
        # upgrades and the new code expects a column the old DB doesn't
        # have. We now run `apply_pending_migrations` against
        # PRAGMA user_version. On a fresh DB this is a single v1
        # migration that recreates the original schema. On an existing
        # pre-#151 DB (user_version == 0), same thing — the v1 baseline
        # backfills via IF NOT EXISTS. Future schema changes append
        # migrations; existing DBs upgrade in place.
        with self._conn() as conn:
            from gameplan.core.migrations import apply_pending_migrations
            apply_pending_migrations(conn)

    @staticmethod
    def _validate_and_normalize_file_paths(
        run_id: str, raw: str | None
    ):
        """Parse and validate file_paths from DB.

        Contract (preserved from pre-#255):
          - raw is None or empty  -> None  (column unset / never written)
          - unparseable JSON      -> None  (logged, defensive recovery)
          - parsed is not a list  -> []    (logged, #255 reset for type drift)
          - parsed is a list      -> list[str], non-string elements filtered

        Returns None when the column was never set (preserves the
        existing ``rec.file_paths is None`` semantic pinned by
        ``test_update_run_without_file_paths_leaves_column_none``
        and ``test_get_run_handles_unparseable_json``). Returns []
        only for the new #255 case: a value was written but it's
        not a list.
        """
        if raw is None or raw == "":
            return None
        try:
            parsed = _json.loads(raw)
        except (ValueError, TypeError):
            log.warning(
                "run %s has unparseable file_paths JSON; treating as None",
                run_id,
            )
            return None
        if not isinstance(parsed, list):
            log.warning(
                "run %s has invalid file_paths type %s; resetting to []",
                run_id,
                type(parsed).__name__,
            )
            return []
        # Ensure all elements are strings (defense-in-depth).
        return [str(x) for x in parsed if isinstance(x, str)]

    @classmethod
    def _run_record_from_row(cls, row: sqlite3.Row) -> RunRecord:
        """Build RunRecord from a row, filtering to fields known at this schema version.

        Future migrations may add columns to the runs table. `SELECT *`
        returns those columns, but dataclass construction would fail with
        TypeError. This helper strips unknown columns before construction.
        """
        d = dict(row)
        known_fields = set(RunRecord.__dataclass_fields__)
        # #255: filter to known fields only
        d = {k: v for k, v in d.items() if k in known_fields}
        # #255: normalize file_paths to list[str]
        d["file_paths"] = cls._validate_and_normalize_file_paths(
            d.get("run_id", "?"), d.get("file_paths")
        )
        return RunRecord(**d)

    # ----- runs -----

    def insert_run(
        self,
        run_id: str,
        ticket_id: int,
        project: str,
        status: str,
        started_at: datetime,
        plan_name: Optional[str] = None,
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO runs
                   (run_id, ticket_id, project, plan_name, status, started_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (run_id, ticket_id, project, plan_name, status,
                 started_at.isoformat()),
            )

    def update_run(
        self,
        run_id: str,
        status: Optional[str] = None,
        ended_at: Optional[datetime] = None,
        branch: Optional[str] = None,
        pr_url: Optional[str] = None,
        cost_usd: Optional[float] = None,
        error: Optional[str] = None,
        file_paths: Optional[list] = None,
    ) -> None:
        """Update mutable fields on a run. None means "leave alone"."""
        sets = []
        params: list = []
        if status is not None:
            sets.append("status = ?")
            params.append(status)
        if ended_at is not None:
            sets.append("ended_at = ?")
            params.append(ended_at.isoformat())
        if branch is not None:
            sets.append("branch = ?")
            params.append(branch)
        if pr_url is not None:
            sets.append("pr_url = ?")
            params.append(pr_url)
        if cost_usd is not None:
            sets.append("cost_usd = ?")
            params.append(cost_usd)
        if file_paths is not None:
            # #176: JSON-encode the list. Stored as TEXT — see
            # the docstring on RunRecord.file_paths.
            import json as _json
            sets.append("file_paths = ?")
            params.append(_json.dumps(list(file_paths)))
        if error is not None:
            sets.append("error = ?")
            params.append(error)
        if not sets:
            return
        params.append(run_id)
        with self._conn() as conn:
            conn.execute(f"UPDATE runs SET {', '.join(sets)} WHERE run_id = ?", params)

    # Default cap on raw_output persisted to step_results. Configurable
    # via GAMEPLAN_STEP_OUTPUT_CAP_KB env var (in KB). The full output
    # is captured by the runner into a per-step log file under
    # ~/.gameplan/runs/<run_id>/ so a truncated DB row doesn't lose
    # data — it just keeps the DB small.
    DEFAULT_OUTPUT_CAP_KB = 200

    @classmethod
    def _output_cap_bytes(cls) -> int:
        import os
        try:
            kb = int(os.environ.get("GAMEPLAN_STEP_OUTPUT_CAP_KB", ""))
        except ValueError:
            kb = cls.DEFAULT_OUTPUT_CAP_KB
        if kb <= 0:
            kb = cls.DEFAULT_OUTPUT_CAP_KB
        return kb * 1024

    @staticmethod
    def _truncate_output(text: str, cap_bytes: int) -> tuple[str, bool]:
        """Truncate `text` to <= cap_bytes, returning (text, was_truncated).

        We truncate at the byte level, then re-decode safely so we
        never end up with a partial multi-byte character at the end.
        Returns the (possibly-truncated) text + whether truncation
        actually happened.
        """
        if not text or cap_bytes <= 0:
            return text, False
        encoded = text.encode("utf-8", errors="replace")
        if len(encoded) <= cap_bytes:
            return text, False
        # Keep cap_bytes minus a small marker budget.
        marker_budget = 80
        keep = max(0, cap_bytes - marker_budget)
        truncated_bytes = encoded[:keep]
        # Decode ignoring any trailing partial character. The
        # errors='replace' here would replace with U+FFFD, which is
        # undesirable at the boundary. Use 'ignore' to drop a
        # trailing partial codepoint.
        truncated = truncated_bytes.decode("utf-8", errors="ignore")
        return truncated, True

    def record_step_result(
        self, run_id: str, step_id: str, attempt: int, result: dict
    ) -> None:
        """Persist one step attempt's result for audit/debugging.

        Every attempt writes a row — including failures and retries —
        so a pilot run's full trajectory (what the model said, which
        branch it claimed, what outcome was parsed) survives worktree
        cleanup. raw_output is the hermes answer verbatim; it is the
        primary debugging artifact when a model misbehaves.

        #150: also updates `runs.cost_usd` in the SAME transaction
        so the rollup is crash-safe. If the runner dies between
        writing the step_results row and updating the runs row, both
        either land or neither does — the cost reflects what was
        actually persisted.

        H3 (#169): `record_step_result` is the canonical writer for
        `runs.cost_usd`. `cost_ledger` (`record_cost`) is now a
        derived audit log only and does NOT touch `runs.cost_usd`.
        Every code path that adds cost must go through this method.
        """
        cost = float(result.get("cost_usd") or 0.0)
        # #149: truncate raw_output to a configurable cap so a
        # chatty LLM doesn't bloat the SQLite DB. The full output is
        # also captured by the runner into a per-step log file, so
        # nothing is lost — the DB row just becomes a pointer + a
        # readable summary.
        raw_output, was_truncated = self._truncate_output(
            result.get("raw_output") or "",
            self._output_cap_bytes(),
        )
        if was_truncated:
            original_bytes = len((result.get("raw_output") or "").encode("utf-8"))
            raw_output = (
                raw_output
                + f"\n[truncated: original={original_bytes} bytes, "
                f"cap={self._output_cap_bytes()} bytes]"
            )
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO step_results
                   (run_id, step_id, attempt, outcome, summary, branch,
                    raw_output, cost_usd, ts)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id,
                    step_id,
                    attempt,
                    result.get("outcome"),
                    result.get("summary"),
                    result.get("branch"),
                    raw_output,
                    cost,
                    datetime.now().isoformat(),
                ),
            )
            # Crash-safe rollup: update runs.cost_usd atomically with
            # the step_results write. We sum step_results.cost_usd
            # for this run — survives partial writes because both
            # the INSERT and the UPDATE happen inside the same
            # connection's transaction.
            conn.execute(
                """UPDATE runs SET cost_usd = (
                     SELECT COALESCE(SUM(cost_usd), 0) FROM step_results
                     WHERE run_id = ?
                   ) WHERE run_id = ?""",
                (run_id, run_id),
            )

    def list_step_results(self, run_id: str) -> list[dict]:
        """All step attempts for a run, oldest first. Debugging view."""
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT step_id, attempt, outcome, summary, branch,
                          raw_output, cost_usd, ts
                   FROM step_results WHERE run_id = ?
                   ORDER BY id ASC""",
                (run_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_run(self, run_id: str) -> Optional[RunRecord]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        if row is None:
            return None
        return self._run_record_from_row(row)

    def get_run_by_project_ticket(
        self,
        project: str,
        ticket_id: int,
    ) -> Optional[RunRecord]:
        """Return the most recent run row for (project, ticket_id).

        Used by the detach daemon to recover a child run's actual
        final status (and run_id) after cmd_run returns. Newest-first
        via started_at. Keying on the (project, ticket) tuple makes
        the query unambiguous even when many detached children for
        the same project land in the same second — the legacy
        before/after DB-diff heuristic could pick the wrong run_id
        in that race. See #177.
        """
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM runs WHERE project = ? AND ticket_id = ? "
                "ORDER BY started_at DESC LIMIT 1",
                (project, ticket_id),
            ).fetchone()
        if row is None:
            return None
        # #255: same row -> record normalization as get_run/list_runs
        # (filter unknown future columns + validate file_paths).
        return self._run_record_from_row(row)

    def list_runs(
        self,
        since: Optional[datetime] = None,
        project: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50,
    ) -> list[RunRecord]:
        """List recent runs. Newest first."""
        where = []
        params: list = []
        if since is not None:
            where.append("started_at >= ?")
            params.append(since.isoformat())
        if project is not None:
            where.append("project = ?")
            params.append(project)
        if status is not None:
            where.append("status = ?")
            params.append(status)
        sql = "SELECT * FROM runs"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY started_at DESC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._run_record_from_row(r) for r in rows]

    # ----- notes (do_remember step) -----

    def insert_note(
        self,
        *,
        run_id: Optional[str],
        project: str,
        ticket_id: Optional[int],
        key: str,
        value: str,
        tags: Optional[str] = None,
        created_at: Optional[datetime] = None,
    ) -> int:
        """Persist one operator-curated note. Returns the row id.

        Notes are key/value/dimension-tagged strings that survive
        across runs. The (project, key) index makes lookup by
        key cheap; (project, ticket_id, key) scopes to a ticket.

        Tags are a comma-separated string, not normalized. Operators
        query by exact match (e.g. WHERE tags LIKE '%urgent%').

        `run_id` is optional — notes aren't tied to a single run; they
        represent operator knowledge that may outlive the run that
        created them.
        """
        if created_at is None:
            created_at = datetime.now(timezone.utc)
        with self._conn() as conn:
            cur = conn.execute(
                """INSERT INTO notes
                   (run_id, project, ticket_id, key, value, tags, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (run_id, project, ticket_id, key, value, tags, created_at.isoformat()),
            )
            rowid = cur.lastrowid
            if rowid is None:
                raise RuntimeError("INSERT failed: no rowid returned (trigger or virtual table?)")
        return int(rowid)

    def list_notes(
        self,
        *,
        project: str,
        key: Optional[str] = None,
        ticket_id: Optional[int] = None,
        limit: int = 50,
    ) -> list[dict]:
        """List notes scoped to a project (and optionally key/ticket).

        Newest first. Returns list of dicts with the row's columns.
        """
        where = ["project = ?"]
        params: list = [project]
        if key is not None:
            where.append("key = ?")
            params.append(key)
        if ticket_id is not None:
            where.append("ticket_id = ?")
            params.append(ticket_id)
        params.append(limit)
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT id, run_id, project, ticket_id, key, value, tags, created_at "
                f"FROM notes WHERE {' AND '.join(where)} "
                f"ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_note(self, note_id: int) -> None:
        """Delete one note by id. Idempotent — silently no-op if not found."""
        with self._conn() as conn:
            conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))

    # ----- in-flight run queries (do_wait_for_related step) -----

    def list_in_flight_runs(
        self,
        *,
        project: str,
        exclude_run_id: Optional[str] = None,
        exclude_statuses: tuple[str, ...] = (
            "completed", "failed", "infra-failure",
            "budget_exceeded", "needs_human", "cancelled",
            "timed_out",
        ),
        since: Optional[datetime] = None,
        limit: int = 50,
    ) -> list[RunRecord]:
        """List runs on the same project that are still in flight.

        "In flight" = status NOT in exclude_statuses (defaults to
        the canonical terminal set). The caller passes an explicit
        terminal-status tuple so this helper stays decoupled from
        what "terminal" means in a particular workflow.

        `exclude_run_id` lets the caller filter out its own run
        (otherwise a step waiting on related runs would wait
        forever on itself).

        Returns RunRecords newest-first.
        """
        where = ["project = ?"]
        params: list = [project]
        # NOT IN with empty tuple → treat as no exclusion.
        if exclude_statuses:
            placeholders = ",".join("?" for _ in exclude_statuses)
            where.append(f"status NOT IN ({placeholders})")
            params.extend(exclude_statuses)
        if exclude_run_id is not None:
            where.append("run_id != ?")
            params.append(exclude_run_id)
        if since is not None:
            where.append("started_at >= ?")
            params.append(since.isoformat())
        params.append(limit)
        sql = f"SELECT * FROM runs WHERE {' AND '.join(where)} ORDER BY started_at DESC LIMIT ?"
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        # #255: normalize rows the same way as get_run/list_runs so a
        # future migration adding a column cannot crash this path.
        return [self._run_record_from_row(r) for r in rows]

    def list_runs_by_status(
        self,
        *,
        project: str,
        statuses: tuple[str, ...],
        since: Optional[datetime] = None,
        limit: int = 50,
    ) -> list[RunRecord]:
        """List runs whose status is in `statuses`.

        Used by do_wait_for_related to detect when a previously
        in-flight related run has reached a terminal state.
        """
        where = ["project = ?", f"status IN ({','.join('?' for _ in statuses)})"]
        params: list = [project, *statuses]
        if since is not None:
            where.append("started_at >= ?")
            params.append(since.isoformat())
        params.append(limit)
        sql = f"SELECT * FROM runs WHERE {' AND '.join(where)} ORDER BY started_at DESC LIMIT ?"
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        # #255: normalize rows the same way as get_run/list_runs so a
        # future migration adding a column cannot crash this path.
        return [self._run_record_from_row(r) for r in rows]

    # ----- file_paths (#176, #175) -----

    def list_recent_run_file_paths(
        self,
        *,
        project: str,
        since: Optional[datetime] = None,
        limit: int = 20,
    ) -> list[tuple[str, list[str]]]:
        """Return (run_id, file_paths) for recent runs on a project.

        Used by do_wait_for_overlap to compute intersection with the
        caller's wait_for_overlap_globs. Newest-first.
        """
        import json as _json
        where = ["project = ?", "file_paths IS NOT NULL"]
        params: list = [project]
        if since is not None:
            where.append("started_at >= ?")
            params.append(since.isoformat())
        params.append(limit)
        sql = (
            f"SELECT run_id, file_paths FROM runs WHERE {' AND '.join(where)} "
            f"ORDER BY started_at DESC LIMIT ?"
        )
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        out = []
        for row in rows:
            try:
                fp = _json.loads(row["file_paths"])
                if isinstance(fp, list):
                    out.append((row["run_id"], fp))
            except (ValueError, TypeError):
                continue
        return out

    # ----- cost ledger -----

    def record_cost(
        self,
        run_id: str,
        profile: str,
        amount_usd: float,
        model: Optional[str] = None,
        ts: Optional[datetime] = None,
    ) -> None:
        """Append a cost-ledger entry. Idempotent re: parent run record
        (FK constraint on run_id).

        H3 (#169): `cost_ledger` is a derived/audit log, not a
        source of truth for `runs.cost_usd`. The canonical rollup
        lives in `record_step_result`, which updates `runs.cost_usd`
        from `SUM(step_results.cost_usd)` in the same transaction
        as the step_results INSERT. This method used to also
        write to `runs.cost_usd` (using SUM(cost_ledger)), which
        created a race: whichever of `record_step_result` /
        `record_cost` ran last won, and a crash between them left
        the rollup reflecting whichever landed first.

        We now write ONLY to `cost_ledger` here. If you have a
        caller that needs to add cost without writing a step_results
        row, route it through `record_step_result` (it accepts a
        `cost_usd` field even when outcome is a failure) — that is
        the only path that updates the run-level rollup.
        """
        ts = ts or datetime.now()
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO cost_ledger
                   (run_id, profile, model, amount_usd, ts)
                   VALUES (?, ?, ?, ?, ?)""",
                (run_id, profile, model, amount_usd, ts.isoformat()),
            )
            # NOTE: no longer touches runs.cost_usd. The runner
            # calls both record_step_result (canonical) and
            # record_cost (audit) per step; the rollup is owned by
            # record_step_result and reflects step_results only.

    def cost_total(
        self,
        month: Optional[str] = None,
        project: Optional[str] = None,
    ) -> float:
        """Sum cost_ledger entries. Optional month filter (YYYY-MM)."""
        where = []
        params: list = []
        if month is not None:
            where.append("ts LIKE ?")
            params.append(f"{month}%")
        if project is not None:
            where.append("run_id IN (SELECT run_id FROM runs WHERE project = ?)")
            params.append(project)
        sql = "SELECT COALESCE(SUM(amount_usd), 0) FROM cost_ledger"
        if where:
            sql += " WHERE " + " AND ".join(where)
        with self._conn() as conn:
            row = conn.execute(sql, params).fetchone()
        return float(row[0]) if row else 0.0

    def get_rollup(
        self,
        by: str = "profile",
        month: Optional[str] = None,
        project: Optional[str] = None,
    ) -> dict[str, float]:
        """Group cost_ledger entries by `by` (profile or ticket).

        Returns a dict mapping the grouping key (profile name or
        ticket_id as str) to USD totals. Multiple runs in the same
        group sum.

        month: "YYYY-MM" filter, or None for all-time.
        project: optional owner/repo filter via the runs table.

        SQL is parameterized (no f-string interpolation of user input).
        """
        if by not in ("profile", "ticket"):
            raise ValueError(f"by must be 'profile' or 'ticket', got {by!r}")
        column = "profile" if by == "profile" else "run_id"
        where = []
        params: list = []
        if month is not None:
            where.append("ts LIKE ?")
            params.append(f"{month}%")
        if project is not None:
            where.append("run_id IN (SELECT run_id FROM runs WHERE project = ?)")
            params.append(project)
        sql = f"SELECT {column}, ROUND(SUM(amount_usd), 4) FROM cost_ledger"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += f" GROUP BY {column} ORDER BY 2 DESC"
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return {str(k): float(v) for k, v in rows}

    def cost_total_by_ticket(self, ticket_id: int) -> float:
        """Sum cost_ledger entries for a specific ticket_id (via JOIN on runs)."""
        sql = (
            "SELECT COALESCE(SUM(amount_usd), 0) FROM cost_ledger "
            "WHERE run_id IN (SELECT run_id FROM runs WHERE ticket_id = ?)"
        )
        with self._conn() as conn:
            row = conn.execute(sql, (ticket_id,)).fetchone()
        return float(row[0]) if row else 0.0

    def delete_run(self, run_id: str) -> None:
        """Delete one run and all its child rows.

        #155: cascades via explicit per-table DELETE because SQLite
        FK constraints aren't enforced by default. Order:
        cost_ledger → step_results → runs. Idempotent: deleting a
        missing run is a no-op.
        """
        with self._conn() as conn:
            conn.execute("DELETE FROM cost_ledger WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM step_results WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM runs WHERE run_id = ?", (run_id,))

    # #156: backup the SQLite DB to a destination path using the
    # atomic `.backup()` API. Safe to call while the runner is
    # writing — SQLite serializes this against ongoing writes so we
    # never see a half-committed page.
    def backup_to(self, dest_path: str | Path) -> None:
        """Copy the DB to dest_path atomically.

        Uses SQLite's built-in online backup API (since 3.7.x).
        Works while other connections are writing. If `dest_path`
        already exists it's overwritten. Parent directories are
        created as needed.
        """
        dest = Path(dest_path).expanduser()
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as src:
            with sqlite3.connect(str(dest)) as dst:
                src.backup(dst)

    @staticmethod
    def restore_from(backup_path: str | Path, dest_path: str | Path) -> None:
        """Replace the destination DB with the contents of backup_path.

        #156: backups are full DB dumps (because the .backup() API
        writes the whole file), so restore is just an atomic copy.
        We use `Path.replace()` so a running process reading the
        old file won't see a partial write.

        #164: SQLite WAL mode means there's a sibling file (e.g. the
        main DB named ``state.db`` has companions ``state.db-wal`` and
        ``state.db-shm``). The previous implementation unlinked those
        companions unconditionally — corrupting any other process
        that had the destination DB open in WAL mode. Restoring from
        a backup is normally a "I want to nuke my local DB and use the
        backup as ground truth" operation, so we now:

        1. Try ``PRAGMA wal_checkpoint(TRUNCATE)`` on the destination
           first — drains any committed-but-unflushed data into the
           main file and truncates the WAL cleanly.
        2. Open the destination in our own connection with an EXCLUSIVE
           lock during the rename, so no other process can have it
           open across the transition. If we cannot acquire the lock,
           we abort with a clear error.
        3. Do NOT touch -wal/-shm. After the main ``dst.replace()``,
           the old WAL is associated with the OLD inode (now
           unlinked-replaced), so it's harmless to leave in place;
           SQLite will create fresh ones the next time the DB is opened.
        """
        src = Path(backup_path).expanduser()
        dst = Path(dest_path).expanduser()
        if not src.is_file():
            raise FileNotFoundError(f"backup file not found: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)

        # Acquire an exclusive lock on the destination DB so no
        # other process has it open across the rename. This prevents
        # the WAL-corruption footgun the previous unlink-based
        # approach had.
        lock_conn = None
        try:
            # Use sqlite's own locking via a fresh connection in
            # exclusive mode (BEGIN EXCLUSIVE holds the write lock).
            # We open read-write so BEGIN EXCLUSIVE works; SQLite
            # takes a reserved lock immediately on connect.
            lock_conn = sqlite3.connect(
                f"file:{dst}?mode=rwc", uri=True, timeout=10
            )
            lock_conn.execute("BEGIN EXCLUSIVE")
            try:
                # Checkpoint the destination WAL into the main file
                # before replace. If the destination is brand-new
                # (or doesn't exist yet) this is a no-op.
                try:
                    lock_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.DatabaseError:
                    pass  # no WAL on a fresh DB; SQLite returns SQLITE_OK

                # Copy backup → tmp → atomic rename into dst.
                import tempfile
                with tempfile.NamedTemporaryFile(
                    dir=str(dst.parent), delete=False, prefix=".restore-"
                ) as tmp:
                    tmp_path = Path(tmp.name)
                try:
                    shutil.copy2(src, tmp_path)
                    tmp_path.replace(dst)
                except Exception:
                    tmp_path.unlink(missing_ok=True)
                    raise

                lock_conn.execute("COMMIT")
            except Exception:
                try:
                    lock_conn.execute("ROLLBACK")
                except sqlite3.DatabaseError:
                    pass
                raise
        except sqlite3.OperationalError as e:
            # Could not acquire exclusive lock — another process has
            # the destination DB open. Refuse rather than risk
            # corrupting the WAL view of that process.
            raise RuntimeError(
                f"cannot restore {dst}: another process has the database "
                f"open (close any running gameplan, Tauri webview, or "
                f"`gameplan watch` instances first): {e}"
            ) from e
        finally:
            if lock_conn is not None:
                try:
                    lock_conn.close()
                except sqlite3.DatabaseError:
                    pass
        # NOTE: we do NOT unlink dst-wal / dst-shm. They are
        # associated with the old inode we just replaced; SQLite
        # will create fresh ones on next open. Unlinking them
        # races with any process that had dst open in WAL mode
        # and would corrupt that process's view.

    def close(self) -> None:
        """No-op for now (connections are opened/closed per-call via _conn()).

        Present for API symmetry with future versions that may pool
        connections, and to give cmd_cost a clean teardown point.
        Idempotent.
        """
        return None
