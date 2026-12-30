"""Tests for gameplan.core.sqlite."""

from __future__ import annotations

import threading
from datetime import datetime, timezone

import gameplan.core.sqlite  # noqa: F401
import pytest

from gameplan.core.sqlite import DEFAULT_DB_PATH, GameplanDB, RunRecord


def test_init_creates_schema(tmp_db_path):
    """A fresh DB has the expected tables."""
    db = GameplanDB(tmp_db_path)
    # Insert a row to verify schema is OK
    db.insert_run("r1", ticket_id=573, project="example/project",
                  status="running",
                  started_at=datetime.now(timezone.utc),
                  plan_name="example-default")
    row = db.get_run("r1")
    assert row is not None
    assert row.ticket_id == 573


def test_wal_mode_is_set(tmp_db_path):
    """WAL mode must be enabled for concurrent-writer safety."""
    db = GameplanDB(tmp_db_path)
    db.insert_run("r1", ticket_id=1, project="p", status="running",
                  started_at=datetime.now(timezone.utc))
    with db._conn() as conn:
        result = conn.execute("PRAGMA journal_mode").fetchone()
    assert result[0].lower() == "wal"


def test_insert_and_get_run(tmp_db_path):
    """Round-trip a run record."""
    db = GameplanDB(tmp_db_path)
    db.insert_run("r1", ticket_id=573, project="example/project",
                  status="running",
                  started_at=datetime.now(timezone.utc),
                  plan_name="example-default")
    row = db.get_run("r1")
    assert row is not None
    assert row.run_id == "r1"
    assert row.ticket_id == 573
    assert row.project == "example/project"
    assert row.status == "running"
    assert row.plan_name == "example-default"
    assert row.cost_usd == 0.0


def test_update_run_partial(tmp_db_path):
    """update_run with None args leaves fields alone."""
    db = GameplanDB(tmp_db_path)
    db.insert_run("r1", ticket_id=1, project="p", status="running",
                  started_at=datetime.now(timezone.utc))
    db.update_run("r1", status="completed")
    assert db.get_run("r1").status == "completed"
    # Other fields still default
    assert db.get_run("r1").ticket_id == 1


def test_update_run_records_cost_and_pr(tmp_db_path):
    """Multiple update_run calls accumulate fields."""
    db = GameplanDB(tmp_db_path)
    db.insert_run("r1", ticket_id=1, project="p", status="running",
                  started_at=datetime.now(timezone.utc))
    db.update_run("r1", branch="iacp/autofix-1-test")
    db.update_run("r1", pr_url="https://github.com/x/y/pull/42")
    db.update_run("r1", ended_at=datetime.now(timezone.utc), cost_usd=0.05)
    row = db.get_run("r1")
    assert row.branch == "iacp/autofix-1-test"
    assert row.pr_url == "https://github.com/x/y/pull/42"
    assert row.cost_usd == 0.05
    assert row.ended_at is not None


def test_record_cost_aggregates(tmp_db_path):
    """H3 (#169): `record_cost` is now an audit-log insert only —
    it does NOT update `runs.cost_usd` (that field is the canonical
    rollup of `step_results.cost_usd`, written by `record_step_result`).
    `cost_ledger` itself still aggregates for reporting queries; this
    test pins both halves of that contract.
    """
    db = GameplanDB(tmp_db_path)
    db.insert_run("r1", ticket_id=1, project="p", status="running",
                  started_at=datetime.now(timezone.utc))
    db.record_cost("r1", "example-coder", 0.01, model="MiniMax-M3")
    db.record_cost("r1", "example-validator-alt", 0.005, model="kimi-k3")
    db.record_cost("r1", "example-coder", 0.002, model="MiniMax-M3")
    row = db.get_run("r1")
    # runs.cost_usd is NOT touched by record_cost — still 0.
    assert row.cost_usd == 0.0
    # cost_ledger aggregates the audit-log entries (still 0.017).
    assert abs(db.cost_total() - 0.017) < 1e-9


def test_list_runs_filters(tmp_db_path):
    """list_runs with project filter returns only that project's runs."""
    db = GameplanDB(tmp_db_path)
    db.insert_run("r1", ticket_id=1, project="example/project",
                  status="running", started_at=datetime.now(timezone.utc))
    db.insert_run("r2", ticket_id=2, project="example/app-two",
                  status="running", started_at=datetime.now(timezone.utc))
    db.insert_run("r3", ticket_id=3, project="example/project",
                  status="completed", started_at=datetime.now(timezone.utc))
    aac_runs = db.list_runs(project="example/project")
    assert len(aac_runs) == 2
    assert {r.run_id for r in aac_runs} == {"r1", "r3"}


def test_list_runs_since_filter(tmp_db_path):
    """list_runs with since= filters to recent runs only."""
    db = GameplanDB(tmp_db_path)
    old_time = datetime(2020, 1, 1, tzinfo=timezone.utc)
    new_time = datetime(2030, 1, 1, tzinfo=timezone.utc)
    db.insert_run("r1", ticket_id=1, project="p", status="running",
                  started_at=old_time)
    db.insert_run("r2", ticket_id=2, project="p", status="running",
                  started_at=new_time)
    # since=2025 should include only r2
    recent = db.list_runs(since=datetime(2025, 1, 1, tzinfo=timezone.utc))
    assert len(recent) == 1
    assert recent[0].run_id == "r2"


def test_cost_total(tmp_db_path):
    """cost_total aggregates by month and project filters."""
    db = GameplanDB(tmp_db_path)
    db.insert_run("r1", ticket_id=1, project="example/project",
                  status="running", started_at=datetime.now(timezone.utc))
    db.insert_run("r2", ticket_id=2, project="example/app-two",
                  status="running", started_at=datetime.now(timezone.utc))
    db.record_cost("r1", "p1", 0.01)
    db.record_cost("r1", "p2", 0.02)
    db.record_cost("r2", "p1", 0.05)
    assert abs(db.cost_total() - 0.08) < 1e-9
    assert abs(db.cost_total(project="example/project") - 0.03) < 1e-9
    # month filter — no entries in 2030, so zero
    assert abs(db.cost_total(month="2030-01") - 0.0) < 1e-9


def test_concurrent_writers_do_not_corrupt(tmp_db_path):
    """Multiple threads writing to the same DB should not lose data
    under SQLite's WAL mode (each connection gets its own transaction)."""
    db = GameplanDB(tmp_db_path)
    errors = []

    def writer(prefix: str, count: int):
        try:
            for i in range(count):
                run_id = f"{prefix}-{i}"
                db.insert_run(
                    run_id, ticket_id=i, project="test",
                    status="running",
                    started_at=datetime.now(timezone.utc),
                )
                db.record_cost(run_id, "p", 0.01)
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=writer, args=(f"t{i}", 10))
               for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == [], f"concurrent writers failed: {errors}"
    runs = db.list_runs(limit=100)
    assert len(runs) == 50  # 5 threads × 10 writes


def test_get_run_rejects_non_list_file_paths(tmp_db_path):
    """#255: get_run resets corrupt file_paths to [] and does not raise."""
    import json as _json

    db = GameplanDB(tmp_db_path)
    db.insert_run("r1", ticket_id=1, project="p", status="running",
                  started_at=datetime.now(timezone.utc))

    # Inject corrupt file_paths: a JSON object instead of a list.
    with db._conn() as conn:
        conn.execute(
            "UPDATE runs SET file_paths = ? WHERE run_id = ?",
            (_json.dumps({"foo": "bar"}), "r1"),
        )

    # Must not raise; should return the record with file_paths=[].
    row = db.get_run("r1")
    assert row is not None
    assert row.run_id == "r1"
    assert row.file_paths == []


def test_get_run_rejects_string_file_paths(tmp_db_path):
    """#255: get_run resets a bare JSON string to [] (not a list)."""
    import json as _json

    db = GameplanDB(tmp_db_path)
    db.insert_run("r2", ticket_id=2, project="p", status="running",
                  started_at=datetime.now(timezone.utc))

    # Inject a bare string (JSON-parses to str, not list).
    with db._conn() as conn:
        conn.execute(
            "UPDATE runs SET file_paths = ? WHERE run_id = ?",
            (_json.dumps("just-a-string"), "r2"),
        )

    row = db.get_run("r2")
    assert row is not None
    assert row.file_paths == []


def test_list_runs_rejects_non_list_file_paths(tmp_db_path):
    """#255: list_runs applies the same file_paths validation as get_run."""
    import json as _json

    db = GameplanDB(tmp_db_path)
    db.insert_run("r3", ticket_id=3, project="p", status="running",
                  started_at=datetime.now(timezone.utc))

    with db._conn() as conn:
        conn.execute(
            "UPDATE runs SET file_paths = ? WHERE run_id = ?",
            (_json.dumps({"key": "value"}), "r3"),
        )

    rows = db.list_runs()
    assert len(rows) == 1
    assert rows[0].file_paths == []


def test_get_run_filters_unknown_columns_for_schema_v1(tmp_db_path):
    """#255: get_run does not crash when the DB has extra columns."""
    db = GameplanDB(tmp_db_path)
    db.insert_run("r99", ticket_id=99, project="p", status="running",
                  started_at=datetime.now(timezone.utc))

    # Simulate a future migration adding a column that RunRecord
    # does not know about yet.
    with db._conn() as conn:
        conn.execute("ALTER TABLE runs ADD COLUMN future_col TEXT")
        conn.execute(
            "UPDATE runs SET future_col = ? WHERE run_id = ?",
            ("future-value", "r99"),
        )

    # Must not raise TypeError; should construct RunRecord successfully.
    # We verify the record was constructed and has expected known fields.
    row = db.get_run("r99")
    assert row is not None
    assert row.run_id == "r99"
    assert row.ticket_id == 99
    # Verify the future column value is NOT present in the record
    # (i.e., unknown columns are filtered out silently).
    assert not hasattr(row, "future_col") or getattr(row, "future_col", None) is None


def test_get_run_by_project_ticket_filters_unknown_columns(tmp_db_path):
    """#255: get_run_by_project_ticket survives a future-migration column."""
    db = GameplanDB(tmp_db_path)
    db.insert_run("r7", ticket_id=7, project="p", status="running",
                  started_at=datetime.now(timezone.utc))

    with db._conn() as conn:
        conn.execute("ALTER TABLE runs ADD COLUMN future_col TEXT")
        conn.execute(
            "UPDATE runs SET future_col = ? WHERE run_id = ?",
            ("future-value", "r7"),
        )

    row = db.get_run_by_project_ticket("p", 7)
    assert row is not None
    assert row.run_id == "r7"
    assert not hasattr(row, "future_col") or getattr(row, "future_col", None) is None


def test_get_run_by_project_ticket_rejects_non_list_file_paths(tmp_db_path):
    """#255: get_run_by_project_ticket resets corrupt file_paths to []."""
    import json as _json

    db = GameplanDB(tmp_db_path)
    db.insert_run("r8", ticket_id=8, project="p", status="running",
                  started_at=datetime.now(timezone.utc))
    with db._conn() as conn:
        conn.execute(
            "UPDATE runs SET file_paths = ? WHERE run_id = ?",
            (_json.dumps({"bad": "object"}), "r8"),
        )
    row = db.get_run_by_project_ticket("p", 8)
    assert row is not None
    assert row.file_paths == []


def test_list_in_flight_and_by_status_filter_unknown_columns(tmp_db_path):
    """#255: list_in_flight_runs + list_runs_by_status survive extra columns."""
    db = GameplanDB(tmp_db_path)
    db.insert_run("r10", ticket_id=10, project="p", status="running",
                  started_at=datetime.now(timezone.utc))
    db.insert_run("r11", ticket_id=11, project="p", status="failed",
                  started_at=datetime.now(timezone.utc))

    with db._conn() as conn:
        conn.execute("ALTER TABLE runs ADD COLUMN future_col TEXT")

    in_flight = db.list_in_flight_runs(project="p")
    assert [r.run_id for r in in_flight] == ["r10"]
    by_status = db.list_runs_by_status(project="p", statuses=("failed",))
    assert [r.run_id for r in by_status] == ["r11"]
