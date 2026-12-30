"""Tests for budget_enforcer.

The enforcer is duck-typed against the GameplanDB interface — we use
the real SQLite-backed GameplanDB against a temp file so the test
exercises the same SQL the runner will use."""

from __future__ import annotations

from pathlib import Path
from datetime import datetime, timezone

import pytest

from gameplan.budget_enforcer import (
    BudgetEnforcer,
    BudgetExceeded,
)
from gameplan.core.sqlite import GameplanDB
from gameplan.profile import Profile


def _profile(name: str, budget_usd: float | None) -> Profile:
    p = Profile(
        name=name,
        model_provider="minimax",
        model_id="MiniMax-M3",
        system_prompt="x",
        prompt_template="y",
    )
    p.budget_usd = budget_usd
    return p


@pytest.fixture
def db(tmp_path: Path) -> GameplanDB:
    path = tmp_path / "state.db"
    d = GameplanDB(path)
    d.insert_run(
        run_id="r1",
        ticket_id=1,
        project="example/project",
        status="running",
        started_at=datetime.now(timezone.utc),
        plan_name="test",
    )
    yield d
    d.close()


def test_no_cap_when_budget_is_none(db: GameplanDB) -> None:
    enforcer = BudgetEnforcer()
    p = _profile("unbounded", None)
    db.record_cost("r1", "unbounded", 100.0, model="x")
    # No cap set — check is a no-op.
    enforcer.check(db, "r1", p, p.name, "x")


def test_under_cap_passes(db: GameplanDB) -> None:
    enforcer = BudgetEnforcer()
    p = _profile("capped", 0.10)
    db.record_cost("r1", "capped", 0.05, model="x")
    enforcer.check(db, "r1", p, p.name, "x")  # no raise


def test_exact_cap_passes(db: GameplanDB) -> None:
    """Cap is a hard ceiling; equality should NOT raise."""
    enforcer = BudgetEnforcer()
    p = _profile("capped", 0.10)
    db.record_cost("r1", "capped", 0.10, model="x")
    enforcer.check(db, "r1", p, p.name, "x")  # no raise


def test_over_cap_raises(db: GameplanDB) -> None:
    enforcer = BudgetEnforcer()
    p = _profile("capped", 0.10)
    db.record_cost("r1", "capped", 0.15, model="x")
    with pytest.raises(BudgetExceeded) as exc:
        enforcer.check(db, "r1", p, p.name, "x")
    assert exc.value.profile_name == "capped"
    assert exc.value.cap_usd == pytest.approx(0.10)
    assert exc.value.spent_usd == pytest.approx(0.15)


def test_allow_overrun_escape_hatch(db: GameplanDB) -> None:
    enforcer = BudgetEnforcer(allow_overrun=True)
    p = _profile("capped", 0.10)
    db.record_cost("r1", "capped", 100.0, model="x")
    enforcer.check(db, "r1", p, p.name, "x")  # no raise


def test_spend_is_per_profile_not_per_run(db: GameplanDB) -> None:
    """profile a's cap is independent of profile b's."""
    enforcer = BudgetEnforcer()
    pa = _profile("a", 0.05)
    pb = _profile("b", 0.50)
    # profile a is at 0.04, profile b is at 0.40 (which is b's own budget)
    db.record_cost("r1", "a", 0.04, model="x")
    db.record_cost("r1", "b", 0.40, model="y")
    enforcer.check(db, "r1", pa, pa.name, "x")  # under
    enforcer.check(db, "r1", pb, pb.name, "y")  # under
    # Now blow a's cap; b should still be fine.
    db.record_cost("r1", "a", 0.10, model="x")  # a total 0.14
    with pytest.raises(BudgetExceeded) as exc_a:
        enforcer.check(db, "r1", pa, pa.name, "x")
    assert exc_a.value.profile_name == "a"
    enforcer.check(db, "r1", pb, pb.name, "y")  # b still under


def test_profile_none_is_noop(db: GameplanDB) -> None:
    """fetch_issue uses profiles=[] — the enforcer must not crash."""
    enforcer = BudgetEnforcer()
    db.record_cost("r1", "fetch_issue", 0.0, model=None)
    enforcer.check(db, "r1", None, "fetch_issue", None)


def test_sums_only_this_run(db: GameplanDB) -> None:
    """A previous run's ledger rows must not contribute."""
    enforcer = BudgetEnforcer()
    p = _profile("capped", 0.10)
    # Second run also writes a row
    db.insert_run(
        run_id="r2",
        ticket_id=2,
        project="example/project",
        status="running",
        started_at=datetime.now(timezone.utc),
        plan_name="test",
    )
    db.record_cost("r1", "capped", 0.20, model="x")
    db.record_cost("r2", "capped", 0.05, model="x")
    # r1 should be over; r2 should be under.
    with pytest.raises(BudgetExceeded):
        enforcer.check(db, "r1", p, p.name, "x")
    enforcer.check(db, "r2", p, p.name, "x")