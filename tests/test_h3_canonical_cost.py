"""H3 (#169): canonical-source invariant for runs.cost_usd.

Before the fix, both `record_step_result` and `record_cost` wrote
to `runs.cost_usd` using `SUM()` of their own ledger. If both
methods were called for the same logical write (the runner's
typical flow), the value reflected whichever ran last; a crash
between the two left it reflecting whichever landed first.

After the fix, `step_results` is the canonical source. `record_cost`
still inserts into `cost_ledger` (audit log) but does NOT touch
`runs.cost_usd` — only `record_step_result` does.

Properties verified here:

1. `record_cost` no longer mutates `runs.cost_usd`.
2. `record_step_result` is the sole writer of `runs.cost_usd`,
   using `SUM(step_results.cost_usd)`.
3. After dual-writes (record_step_result + record_cost for the
   same cost), the rollup equals `SUM(step_results.cost_usd)`,
   not `SUM(cost_ledger.amount_usd)` (they can differ).
4. `cost_ledger` remains populated and queryable via the existing
   `cost_total` / `get_rollup` aggregation methods.
5. Cost-rollup survives a simulated partial-write where only the
   step_results INSERT landed (no manual update of runs.cost_usd).
"""
from __future__ import annotations

import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

import pytest

from gameplan.core.sqlite import GameplanDB


def _insert_run(db: GameplanDB, run_id: str) -> None:
    db.insert_run(
        run_id=run_id,
        ticket_id=1,
        project="o/r",
        status="running",
        started_at=datetime.now(),
    )


def test_record_cost_does_not_touch_runs_cost_usd(tmp_path: Path) -> None:
    """The H3 fix: calling record_cost alone must leave runs.cost_usd
    at 0 (record_cost no longer writes to runs.cost_usd)."""
    db = GameplanDB(str(tmp_path / "r.db"))
    _insert_run(db, "audit-only")

    db.record_cost("audit-only", profile="p", amount_usd=1.23, model="m")

    rec = db.get_run("audit-only")
    assert rec is not None
    # cost_ledger got the row, but runs.cost_usd is still 0.
    assert rec.cost_usd == 0.0
    db.close()


def test_record_step_result_remains_canonical_writer(tmp_path: Path) -> None:
    """record_step_result must continue to set runs.cost_usd to
    SUM(step_results.cost_usd) for the run. This is the property
    #150 promised — preserved under H3."""
    db = GameplanDB(str(tmp_path / "r.db"))
    _insert_run(db, "canonical")

    db.record_step_result("canonical", "step-a", 1, {"outcome": "success", "cost_usd": 0.40})
    db.record_step_result("canonical", "step-b", 1, {"outcome": "success", "cost_usd": 0.60})

    rec = db.get_run("canonical")
    assert rec is not None
    assert rec.cost_usd == pytest.approx(1.00)
    db.close()


def test_dual_write_uses_step_results_not_cost_ledger(tmp_path: Path) -> None:
    """The runner's typical flow: per step, call both record_step_result
    AND record_cost. Before H3, runs.cost_usd would reflect whichever
    ran last. After H3, it must equal SUM(step_results.cost_usd)."""
    db = GameplanDB(str(tmp_path / "r.db"))
    _insert_run(db, "dual-write")

    # Step 1: cost 0.10
    db.record_step_result("dual-write", "a", 1, {"outcome": "success", "cost_usd": 0.10})
    db.record_cost("dual-write", "a", 0.99, model="m")  # DIFFERENT amount on purpose

    # Step 2: cost 0.20
    db.record_step_result("dual-write", "b", 1, {"outcome": "success", "cost_usd": 0.20})
    db.record_cost("dual-write", "b", 5.00, model="m")  # DIFFERENT amount

    rec = db.get_run("dual-write")
    assert rec is not None
    # Canonical source is step_results: 0.10 + 0.20 = 0.30.
    # The bogus record_cost values (0.99 + 5.00) must NOT influence
    # the rollup.
    assert rec.cost_usd == pytest.approx(0.30)

    # But cost_ledger still has the audit log values.
    assert db.cost_total() == pytest.approx(5.99)

    db.close()


def test_cost_ledger_aggregation_still_works(tmp_path: Path) -> None:
    """The cost_ledger table remains a real audit log + reporting
    source. cost_total(), get_rollup(), cost_total_by_ticket() still
    read from it."""
    db = GameplanDB(str(tmp_path / "r.db"))
    _insert_run(db, "agg-1")
    _insert_run(db, "agg-2")
    # agg-1 is for ticket 1 (already inserted above with ticket_id=1)
    db.update_run(run_id="agg-2", cost_usd=None)  # noop, just to exercise the path
    # agg-2 needs a distinct ticket_id for the cost_total_by_ticket test
    import sqlite3
    with db._conn() as conn:
        conn.execute("UPDATE runs SET ticket_id = 2 WHERE run_id = 'agg-2'")

    db.record_cost("agg-1", profile="fast", amount_usd=1.0, model="haiku")
    db.record_cost("agg-1", profile="deep", amount_usd=4.0, model="opus")
    db.record_cost("agg-2", profile="fast", amount_usd=2.5, model="haiku")

    # Total
    assert db.cost_total() == pytest.approx(7.5)

    # By profile
    rollup = db.get_rollup(by="profile")
    assert rollup["fast"] == pytest.approx(3.5)
    assert rollup["deep"] == pytest.approx(4.0)

    # By ticket
    assert db.cost_total_by_ticket(1) == pytest.approx(5.0)
    assert db.cost_total_by_ticket(2) == pytest.approx(2.5)

    db.close()


def test_rollup_survives_partial_step_results_write(tmp_path: Path) -> None:
    """Simulate a crash after record_step_result's INSERT but before
    its UPDATE. Hand-craft that scenario, then call record_step_result
    again for the same (run, step, attempt). The rollup must reflect
    the row count, not be inconsistent with persisted data.

    Before H3 this also worked. After H3 this MUST still work because
    record_step_result is the canonical source and uses SUM on its
    own ledger (which is the only ledger it owns).
    """
    db_path = str(tmp_path / "r.db")
    db = GameplanDB(db_path)
    _insert_run(db, "partial")

    # Simulate: step_results INSERT landed but runs.cost_usd update
    # was lost.
    raw = sqlite3.connect(db_path)
    raw.execute(
        """INSERT INTO step_results
           (run_id, step_id, attempt, outcome, cost_usd, ts)
           VALUES (?, ?, ?, ?, ?, ?)""",
        ("partial", "x", 1, "success", 0.30, datetime.now().isoformat()),
    )
    raw.commit()
    raw.close()

    # Pre: runs.cost_usd still 0 (the simulated crash).
    rec0 = db.get_run("partial")
    assert rec0 is not None
    assert rec0.cost_usd == 0.0

    # Recover: record_step_result is re-called. It INSERTs a second
    # row AND rolls up SUM(step_results.cost_usd) in the same
    # transaction. Final rollup = 0.60.
    db.record_step_result("partial", "x", 1, {"outcome": "success", "cost_usd": 0.30})

    rec1 = db.get_run("partial")
    assert rec1 is not None
    assert rec1.cost_usd == pytest.approx(0.60)

    db.close()


def test_record_cost_alone_does_not_double_count_when_step_already_recorded(
    tmp_path: Path,
) -> None:
    """The original bug: if both record_step_result(0.10) and
    record_cost(0.99) ran for the same step, runs.cost_usd used to
    reflect 0.99 (or 0.10 depending on order). After H3 the rollup
    is exclusively the sum of step_results rows — so a subsequent
    record_cost does NOT add to runs.cost_usd.

    This is the core H3 invariant — preventing the "two sources of
    truth" conflict by construction.
    """
    db = GameplanDB(str(tmp_path / "r.db"))
    _insert_run(db, "no-double-count")

    db.record_step_result("no-double-count", "s", 1, {"outcome": "success", "cost_usd": 0.10})
    db.record_cost("no-double-count", "s", 0.99, model="m")
    db.record_cost("no-double-count", "s", 0.88, model="m")

    rec = db.get_run("no-double-count")
    assert rec is not None
    # Step_results has exactly one row (0.10). The two record_cost
    # calls wrote 0.99 + 0.88 to cost_ledger, but the rollup must
    # be 0.10 — NOT 0.10 + 0.99 + 0.88.
    assert rec.cost_usd == pytest.approx(0.10)

    # cost_ledger contains both bogus rows.
    assert db.cost_total() == pytest.approx(1.87)

    db.close()


def test_cost_ledger_remains_separate_audit_table(tmp_path: Path) -> None:
    """H3 explicitly preserves cost_ledger as an audit log. This test
    pins the contract: cost_ledger INSERTs survive even if runs.cost_usd
    stays at 0 (because record_cost no longer touches runs.cost_usd)."""
    db = GameplanDB(str(tmp_path / "r.db"))
    _insert_run(db, "audit")

    db.record_cost("audit", profile="p1", amount_usd=0.5, model="haiku")
    db.record_cost("audit", profile="p2", amount_usd=1.5, model="opus")

    # cost_ledger has the rows.
    rollup = db.get_rollup(by="profile")
    assert rollup["p1"] == pytest.approx(0.5)
    assert rollup["p2"] == pytest.approx(1.5)

    # runs.cost_usd is zero — record_cost didn't touch it.
    rec = db.get_run("audit")
    assert rec is not None
    assert rec.cost_usd == 0.0

    db.close()

# ---------------------------------------------------------------------------
# Tier-3 / M11: PRAGMA foreign_keys=ON enforcement
# ---------------------------------------------------------------------------


def test_foreign_keys_enforced():
    """#169 / M11: PRAGMA foreign_keys=ON must be set per-connection,
    otherwise ON DELETE CASCADE in the schema silently no-ops.

    Insert a step_results row referencing a non-existent run_id;
    the FK constraint should reject the insert rather than silently
    creating an orphan.
    """
    from gameplan.core.sqlite import GameplanDB
    import sqlite3

    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "fk.db"
        db = GameplanDB(str(path))
        # Verify pragma is actually set.
        with db._connect() as conn:
            fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
            assert fk == 1, f"foreign_keys pragma should be 1, got {fk}"
        # Also verify through public API.
        try:
            db.record_step_result(
                run_id="nonexistent-run",
                step_id="s",
                attempt=1,
                result={"outcome": "success", "cost_usd": 0.0},
            )
        except sqlite3.IntegrityError as e:
            assert "FOREIGN KEY" in str(e), f"unexpected error: {e!r}"
            db.close()
            return
        # If we got here, FK enforcement is OFF — fail the test.
        db.close()
        pytest.fail(
            "FK enforcement is OFF — record_step_result silently "
            "created an orphan row."
        )
