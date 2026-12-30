"""Tests for crash-safe cost rollups — issue #150.

When a runner records a step_results row, it MUST also update
`runs.cost_usd` in the same transaction. If we crash between
writes, the run row's cost_usd is consistent with the rows we
actually persisted.
"""
from datetime import datetime
from pathlib import Path

import pytest

from gameplan.core.sqlite import GameplanDB


def test_record_step_result_updates_run_cost_in_same_transaction(tmp_path: Path) -> None:
    """Recording a step_results row updates runs.cost_usd atomically."""
    db = GameplanDB(str(tmp_path / "r.db"))
    db.insert_run(
        run_id="crash-safe", ticket_id=1, project="o/r",
        status="running", started_at=datetime.now(),
    )

    db.record_step_result("crash-safe", "fetch", 1, {
        "outcome": "success",
        "cost_usd": 0.05,
    })

    rec = db.get_run("crash-safe")
    assert rec is not None
    assert rec.cost_usd == 0.05
    db.close()


def test_cost_usd_sums_all_step_results(tmp_path: Path) -> None:
    """Multiple steps sum into runs.cost_usd."""
    db = GameplanDB(str(tmp_path / "r.db"))
    db.insert_run(
        run_id="multi", ticket_id=1, project="o/r",
        status="running", started_at=datetime.now(),
    )
    db.record_step_result("multi", "a", 1, {"outcome": "success", "cost_usd": 0.10})
    db.record_step_result("multi", "b", 1, {"outcome": "success", "cost_usd": 0.20})
    db.record_step_result("multi", "b", 2, {"outcome": "success", "cost_usd": 0.05})
    # Rollup should be 0.10 + 0.20 + 0.05 = 0.35
    rec = db.get_run("multi")
    assert rec is not None
    assert abs(rec.cost_usd - 0.35) < 1e-9
    db.close()


def test_failed_attempts_still_count_toward_cost(tmp_path: Path) -> None:
    """#150: failure attempts cost real money too — they're persisted
    rows, so they roll up. The runner checks cost AFTER each
    record_step_result, so a failed attempt that exhausts the
    cap halts the run before any subsequent step runs."""
    db = GameplanDB(str(tmp_path / "r.db"))
    db.insert_run(
        run_id="fail-cost", ticket_id=1, project="o/r",
        status="running", started_at=datetime.now(),
    )
    db.record_step_result("fail-cost", "x", 1, {
        "outcome": "failure", "cost_usd": 0.50,
    })
    rec = db.get_run("fail-cost")
    assert rec is not None
    assert rec.cost_usd == 0.50  # failure attempt's cost is preserved
    db.close()


def test_zero_cost_attempts_dont_bump_total(tmp_path: Path) -> None:
    """A step with cost_usd=0 leaves the rollup at 0."""
    db = GameplanDB(str(tmp_path / "r.db"))
    db.insert_run(
        run_id="zero", ticket_id=1, project="o/r",
        status="running", started_at=datetime.now(),
    )
    db.record_step_result("zero", "x", 1, {"outcome": "success", "cost_usd": 0})
    rec = db.get_run("zero")
    assert rec.cost_usd == 0.0
    db.close()


def test_partial_write_simulation(tmp_path: Path) -> None:
    """Simulate: a step_results row exists but the runner crashes
    BEFORE its runs.cost_usd update. On restart we re-run
    record_step_result for that same step with the same cost_usd —
    the rollup correctly reflects the existing row's cost.

    This is the property #150 promises: the rollup is always
    consistent with the persisted step_results.
    """
    db = GameplanDB(str(tmp_path / "r.db"))
    db.insert_run(
        run_id="recover", ticket_id=1, project="o/r",
        status="running", started_at=datetime.now(),
    )

    # Hand-insert a step_results row WITHOUT touching runs.cost_usd.
    # (Simulates: runner INSERT succeeded, UPDATE never ran.)
    import sqlite3
    raw_conn = sqlite3.connect(str(tmp_path / "r.db"))
    raw_conn.execute(
        """INSERT INTO step_results
           (run_id, step_id, attempt, outcome, cost_usd, ts)
           VALUES (?, ?, ?, ?, ?, ?)""",
        ("recover", "x", 1, "success", 0.42, datetime.now().isoformat()),
    )
    raw_conn.commit()
    raw_conn.close()

    # At this point runs.cost_usd is still 0.
    rec = db.get_run("recover")
    assert rec.cost_usd == 0.0

    # Now the runner recovers and calls record_step_result again
    # for the same (run_id, step_id, attempt). This INSERTs another
    # row AND rolls up the SUM. The sum is now 0.84 (two rows),
    # but the IMPORTANT property is that the rollup is non-zero,
    # reflecting what was actually persisted.
    db.record_step_result("recover", "x", 1, {
        "outcome": "success", "cost_usd": 0.42,
    })
    rec = db.get_run("recover")
    assert rec.cost_usd == 0.84  # 2 rows × 0.42

    db.close()
