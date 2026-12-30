"""Tests for do_check_budget step.

Validates threshold check against CostLedger:
- Below threshold: success, remaining_usd in data
- At/over threshold: needs_human, budget_exceeded reason
- Missing/invalid state: failure
- Explicit ticket_id overrides state.ticket_id
- Zero threshold halts on any spend
- Negative remaining (over budget) is still needs_human
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from gameplan.github import CostLedger
from gameplan.steps.do_check_budget import DoCheckBudgetStep


@pytest.fixture
def ledger_in_tmp(tmp_path: Path, monkeypatch):
    """Point the singleton CostLedger at a per-test DB."""
    db = tmp_path / "cost.db"
    # Reset the module-level singleton so it picks up the new path.
    import gameplan.github as gh_mod
    monkeypatch.setattr(gh_mod, "_cost_ledger", None)
    monkeypatch.setattr(
        gh_mod.CostLedger,
        "__init__",
        lambda self, db_path=None: self.__dict__.update(
            _db_path=str(db), _conn=None
        ) or CostLedger._open(self),
    )
    yield gh_mod.get_cost_ledger()


def test_below_threshold_returns_success(ledger_in_tmp):
    ledger_in_tmp.record_cost(42, 0.05)
    state = {"check_budget_max_usd": 1.00, "ticket_id": 42}
    result = DoCheckBudgetStep().run(state, [])
    assert result.outcome == "success"
    assert result.data["spent_usd"] == 0.05
    assert result.data["max_usd"] == 1.00
    assert result.data["remaining_usd"] == pytest.approx(0.95)
    assert result.data["ticket_id"] == 42


def test_at_threshold_returns_needs_human(ledger_in_tmp):
    ledger_in_tmp.record_cost(7, 2.00)
    state = {"check_budget_max_usd": 2.00, "ticket_id": 7}
    result = DoCheckBudgetStep().run(state, [])
    assert result.outcome == "needs_human"
    assert result.data["reason"] == "budget_exceeded"
    assert result.data["spent_usd"] == 2.00
    assert result.data["max_usd"] == 2.00
    assert result.data["remaining_usd"] == 0.0


def test_over_threshold_returns_needs_human(ledger_in_tmp):
    ledger_in_tmp.record_cost(13, 5.00)
    state = {"check_budget_max_usd": 1.00, "ticket_id": 13}
    result = DoCheckBudgetStep().run(state, [])
    assert result.outcome == "needs_human"
    assert result.data["remaining_usd"] == -4.0


def test_missing_max_usd_returns_failure():
    state = {"ticket_id": 1}
    result = DoCheckBudgetStep().run(state, [])
    assert result.outcome == "failure"
    assert "check_budget_max_usd" in result.data["error"]


def test_non_numeric_max_usd_returns_failure():
    state = {"check_budget_max_usd": "not-a-number", "ticket_id": 1}
    result = DoCheckBudgetStep().run(state, [])
    assert result.outcome == "failure"
    assert "numeric" in result.data["error"]


def test_missing_ticket_id_returns_failure():
    state = {"check_budget_max_usd": 1.00}
    result = DoCheckBudgetStep().run(state, [])
    assert result.outcome == "failure"
    assert "ticket_id" in result.data["error"]


def test_explicit_check_budget_ticket_id_overrides_state(ledger_in_tmp):
    ledger_in_tmp.record_cost(100, 0.10)
    ledger_in_tmp.record_cost(200, 0.90)
    state = {
        "check_budget_max_usd": 0.50,
        "ticket_id": 100,
        "check_budget_ticket_id": 200,
    }
    result = DoCheckBudgetStep().run(state, [])
    assert result.outcome == "needs_human"
    assert result.data["ticket_id"] == 200
    assert result.data["spent_usd"] == 0.90


def test_zero_threshold_halts_on_any_spend(ledger_in_tmp):
    ledger_in_tmp.record_cost(99, 0.001)
    state = {"check_budget_max_usd": 0.0, "ticket_id": 99}
    result = DoCheckBudgetStep().run(state, [])
    assert result.outcome == "needs_human"


def test_uncosted_ticket_returns_success_with_zero_spent():
    """A ticket with no ledger entries should pass any threshold > 0."""
    state = {"check_budget_max_usd": 1.00, "ticket_id": 999999}
    result = DoCheckBudgetStep().run(state, [])
    assert result.outcome == "success"
    assert result.data["spent_usd"] == 0.0
    assert result.data["remaining_usd"] == 1.0


def test_result_data_includes_spent_and_remaining(ledger_in_tmp):
    """Result.data carries spent/remaining for downstream steps.

    The runner merges StepResult.data into state.steps[<step_id>] via
    as_step_record. Downstream steps read it from state.step_result(...).
    """
    ledger_in_tmp.record_cost(55, 0.42)
    state = {"check_budget_max_usd": 5.00, "ticket_id": 55}
    result = DoCheckBudgetStep().run(state, [])
    assert result.outcome == "success"
    assert result.data["spent_usd"] == 0.42
    assert result.data["remaining_usd"] == pytest.approx(4.58)
