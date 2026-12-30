"""Tests for do_recall_prior_runs step.

The step queries state.db for prior runs matching a strategy
(ticket_id / branch / all) and returns compact summaries.
Tests use a real temp-DB (via monkeypatch) so we exercise the
full DB round-trip rather than mocking the DB at a too-coarse
granularity.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest

from gameplan.core.sqlite import GameplanDB


# ---------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------


@pytest.fixture
def temp_db(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> GameplanDB:
    """Create a fresh state.db in a temp dir and point GameplanDB at it.

    Schema mirrors src/gameplan/core/sqlite.py — kept in sync manually.
    """
    db_path = tmp_path / "state.db"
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
            cost_usd REAL DEFAULT 0.0,
            error TEXT
        );
        CREATE TABLE step_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            step_id TEXT NOT NULL,
            attempt INTEGER NOT NULL,
            outcome TEXT NOT NULL,
            summary TEXT,
            branch TEXT,
            raw_output TEXT,
            cost_usd REAL,
            ts TEXT
        );
        CREATE TABLE cost_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            profile TEXT NOT NULL,
            model TEXT,
            amount_usd REAL NOT NULL,
            ts TEXT
        );
        CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT);
    """)
    conn.close()

    db = GameplanDB(db_path=db_path)
    # Patch the module-level DEFAULT_DB_PATH so any accidental
    # `GameplanDB()` with no args hits our temp DB instead of the
    # operator's real state.db. Critical because the step under
    # test constructs GameplanDB() without args.
    import gameplan.core.sqlite as sqlite_mod
    monkeypatch.setattr(sqlite_mod, "DEFAULT_DB_PATH", db_path)
    return db


def _days_ago(days: int, hours: int = 0) -> str:
    """Return an ISO-8601 UTC timestamp relative to now so tests stay
    within the default recall_since window regardless of calendar date."""
    return (datetime.now(timezone.utc) - timedelta(days=days, hours=hours)).isoformat()


def _seed_run(
    db: GameplanDB,
    *,
    run_id: str,
    ticket_id: int,
    project: str,
    status: str,
    started_at: str,
    plan_name: str = "test-plan",
    branch: Optional[str] = None,
    pr_url: Optional[str] = None,
    error: Optional[str] = None,
    cost_usd: float = 0.0,
    steps: Optional[list[dict[str, Any]]] = None,
) -> None:
    """Insert a run + optional step_results rows directly."""
    db.insert_run(
        run_id=run_id,
        ticket_id=ticket_id,
        project=project,
        status=status,
        started_at=datetime.fromisoformat(started_at),
        plan_name=plan_name,
    )
    if branch is not None or pr_url is not None or error is not None or cost_usd:
        db.update_run(
            run_id=run_id,
            status=status,
            ended_at=datetime.now(timezone.utc),
            branch=branch,
            pr_url=pr_url,
            cost_usd=cost_usd,
            error=error,
        )
    if steps:
        for s in steps:
            db.record_step_result(
                run_id=run_id,
                step_id=s["step_id"],
                attempt=1,
                result={
                    "outcome": s.get("outcome", "success"),
                    "summary": s.get("summary"),
                    "branch": s.get("branch"),
                    "cost_usd": s.get("cost_usd", 0.0),
                    "raw_output": s.get("raw_output", ""),
                },
            )


# ---------------------------------------------------------------------
# Strategy: ticket_id
# ---------------------------------------------------------------------


class TestTicketIdStrategy:
    """recall_match_strategy=ticket_id filters to runs of the
    same ticket_id. Most common case.
    """

    def test_finds_prior_run_for_same_ticket(
        self, temp_db: GameplanDB, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        _seed_run(temp_db, run_id="aaaa1111", ticket_id=42, project="foo/bar",
                  status="completed", started_at=_days_ago(2),
                  steps=[{"step_id": "code", "outcome": "success",
                          "summary": "shipped", "cost_usd": 0.05}])
        step = DoRecallPriorRunsStep()
        state: dict[str, Any] = {
            "recall_ticket_id": 42,
            "recall_project": "foo/bar",
        }
        result = step.run(state, profiles=[])
        assert result.outcome == "success"
        assert state["recall_prior_runs"][0]["run_id"] == "aaaa1111"
        assert state["recall_prior_runs"][0]["final_outcome"] == "success"

    def test_excludes_other_tickets(
        self, temp_db: GameplanDB, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        _seed_run(temp_db, run_id="t1", ticket_id=42, project="foo/bar",
                  status="completed", started_at=_days_ago(2, hours=1))
        _seed_run(temp_db, run_id="t2", ticket_id=99, project="foo/bar",
                  status="completed", started_at=_days_ago(2))
        state: dict[str, Any] = {"recall_ticket_id": 42, "recall_project": "foo/bar"}
        result = DoRecallPriorRunsStep().run(state, profiles=[])
        assert result.outcome == "success"
        assert len(state["recall_prior_runs"]) == 1
        assert state["recall_prior_runs"][0]["run_id"] == "t1"

    def test_no_matching_ticket_returns_failure_not_infra(
        self, temp_db: GameplanDB, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Nothing to recall is NOT an error. The plan can route on
        outcome=failure to fall through to normal flow."""
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        state: dict[str, Any] = {"recall_ticket_id": 999, "recall_project": "foo/bar"}
        result = DoRecallPriorRunsStep().run(state, profiles=[])
        assert result.outcome == "failure"
        assert state["recall_prior_runs"] == []

    def test_missing_ticket_id_is_infra_failure(
        self, temp_db: GameplanDB,
    ) -> None:
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        state: dict[str, Any] = {"recall_match_strategy": "ticket_id"}
        result = DoRecallPriorRunsStep().run(state, profiles=[])
        assert result.outcome == "infra-failure"


# ---------------------------------------------------------------------
# Strategy: branch
# ---------------------------------------------------------------------


class TestBranchStrategy:
    """recall_match_strategy=branch filters by branch name. Rare
    but useful after a rebase-resume where the ticket_id changes
    but the branch survives.
    """

    def test_finds_runs_with_matching_branch(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        _seed_run(temp_db, run_id="b1", ticket_id=42, project="foo/bar",
                  status="completed", started_at=_days_ago(2, hours=1),
                  branch="fix/issue-42")
        _seed_run(temp_db, run_id="b2", ticket_id=42, project="foo/bar",
                  status="completed", started_at=_days_ago(2),
                  branch="feat/other")
        state: dict[str, Any] = {
            "recall_match_strategy": "branch",
            "recall_branch": "fix/issue-42",
        }
        result = DoRecallPriorRunsStep().run(state, profiles=[])
        assert result.outcome == "success"
        assert len(state["recall_prior_runs"]) == 1
        assert state["recall_prior_runs"][0]["run_id"] == "b1"

    def test_missing_branch_is_infra_failure(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        state: dict[str, Any] = {"recall_match_strategy": "branch"}
        result = DoRecallPriorRunsStep().run(state, profiles=[])
        assert result.outcome == "infra-failure"


# ---------------------------------------------------------------------
# Strategy: all
# ---------------------------------------------------------------------


class TestAllStrategy:
    """recall_match_strategy=all returns the most recent N runs
    regardless of ticket. Cheap "what has the system done lately?"
    view for an operator dashboard.
    """

    def test_returns_most_recent_first(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        _seed_run(temp_db, run_id="old", ticket_id=1, project="a/b",
                  status="completed", started_at=_days_ago(15))
        _seed_run(temp_db, run_id="new", ticket_id=2, project="c/d",
                  status="completed", started_at=_days_ago(1))
        state: dict[str, Any] = {
            "recall_match_strategy": "all",
            "recall_limit": 10,
        }
        result = DoRecallPriorRunsStep().run(state, profiles=[])
        assert result.outcome == "success"
        ids = [r["run_id"] for r in state["recall_prior_runs"]]
        assert ids[0] == "new"
        assert ids[1] == "old"

    def test_honors_limit(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        for i in range(10):
            _seed_run(temp_db, run_id=f"r{i}", ticket_id=i,
                      project="a/b", status="completed",
                      started_at=_days_ago(12 - i))
        state: dict[str, Any] = {
            "recall_match_strategy": "all",
            "recall_limit": 3,
        }
        result = DoRecallPriorRunsStep().run(state, profiles=[])
        assert result.outcome == "success"
        assert len(state["recall_prior_runs"]) == 3


# ---------------------------------------------------------------------
# Status filter
# ---------------------------------------------------------------------


class TestStatusFilter:
    """recall_status_filter restricts results to runs of certain
    statuses. Common case: "show me past failures for this ticket."
    """

    def test_filter_to_failures(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        _seed_run(temp_db, run_id="ok", ticket_id=42, project="a/b",
                  status="completed", started_at=_days_ago(3))
        _seed_run(temp_db, run_id="bad", ticket_id=42, project="a/b",
                  status="failed", started_at=_days_ago(2),
                  error="validator rejected")
        state: dict[str, Any] = {
            "recall_ticket_id": 42,
            "recall_project": "a/b",
            "recall_status_filter": "failed",
        }
        result = DoRecallPriorRunsStep().run(state, profiles=[])
        assert result.outcome == "success"
        assert len(state["recall_prior_runs"]) == 1
        assert state["recall_prior_runs"][0]["run_id"] == "bad"
        assert state["recall_prior_runs"][0]["error"] == "validator rejected"

    def test_filter_to_multiple_statuses(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        _seed_run(temp_db, run_id="s1", ticket_id=42, project="a/b",
                  status="completed", started_at=_days_ago(4))
        _seed_run(temp_db, run_id="s2", ticket_id=42, project="a/b",
                  status="failed", started_at=_days_ago(3))
        _seed_run(temp_db, run_id="s3", ticket_id=42, project="a/b",
                  status="needs_human", started_at=_days_ago(2))
        state: dict[str, Any] = {
            "recall_match_strategy": "all",
            "recall_status_filter": ["failed", "needs_human"],
            "recall_limit": 10,
        }
        result = DoRecallPriorRunsStep().run(state, profiles=[])
        assert result.outcome == "success"
        ids = {r["run_id"] for r in state["recall_prior_runs"]}
        assert ids == {"s2", "s3"}


# ---------------------------------------------------------------------
# Min steps filter
# ---------------------------------------------------------------------


class TestMinStepsFilter:
    """recall_min_steps drops runs that aborted before executing
    the minimum number of steps. Useful when you want a coder
    profile to see only "real" prior attempts, not 5-line aborted
    runs from the fetch step.
    """

    def test_filters_out_short_runs(self, temp_db: GameplanDB) -> None:
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        # Real run with 4 steps
        _seed_run(temp_db, run_id="real", ticket_id=42, project="a/b",
                  status="completed", started_at=_days_ago(3),
                  steps=[
                      {"step_id": "fetch"}, {"step_id": "code"},
                      {"step_id": "validate"}, {"step_id": "pr"},
                  ])
        # Aborted run with 1 step (only fetch)
        _seed_run(temp_db, run_id="aborted", ticket_id=42, project="a/b",
                  status="failed", started_at=_days_ago(2),
                  steps=[{"step_id": "fetch"}])
        state: dict[str, Any] = {
            "recall_match_strategy": "all",
            "recall_min_steps": 3,
            "recall_limit": 10,
        }
        result = DoRecallPriorRunsStep().run(state, profiles=[])
        assert result.outcome == "success"
        ids = {r["run_id"] for r in state["recall_prior_runs"]}
        assert ids == {"real"}


# ---------------------------------------------------------------------
# recall_since normalization (string and datetime object paths)
# ---------------------------------------------------------------------


class TestRecallSince:
    """recall_since accepts both ISO strings and datetime objects.
    Naive values are treated as UTC (not local time) to avoid the
    TypeError from mixing naive/aware datetimes in the DB comparison.
    Uses relative dates (now ± N days) so tests are stable regardless
    of when they run.
    """

    def test_accepts_naive_iso_string(self, temp_db: GameplanDB) -> None:
        """Naive string like '2024-01-01' is treated as UTC (not local).
        This was the original #249 crash: mixing naive string with the
        tz-aware default raised TypeError.
        """
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        _seed_run(
            temp_db, run_id="n1", ticket_id=99, project="a/b",
            status="completed",
            started_at=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
        )
        # Naive string — treated as UTC, not local time.  Must not crash.
        state: dict[str, Any] = {
            "recall_ticket_id": 99,
            "recall_project": "a/b",
            "recall_since": "2024-01-01",  # naive
        }
        result = DoRecallPriorRunsStep().run(state, profiles=[])
        # Must be success or failure (infra-failure = crash)
        assert result.outcome in ("success", "failure")

    def test_accepts_z_suffix_iso_string(self, temp_db: GameplanDB) -> None:
        """Z-suffix string is already UTC; must be preserved correctly."""
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        _seed_run(temp_db, run_id="z1", ticket_id=77, project="c/d",
                  status="completed",
                  started_at=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat())
        state: dict[str, Any] = {
            "recall_ticket_id": 77,
            "recall_project": "c/d",
            "recall_since": "2024-01-01T00:00:00Z",
        }
        result = DoRecallPriorRunsStep().run(state, profiles=[])
        assert result.outcome == "success"
        assert state["recall_prior_runs"][0]["run_id"] == "z1"

    def test_accepts_offset_aware_iso_string(self, temp_db: GameplanDB) -> None:
        """Offset-aware string is converted to UTC."""
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        # 2024-04-01T05:00:00+00:00  ==  2024-03-31T23:00:00+05:00  (UTC)
        _seed_run(temp_db, run_id="o1", ticket_id=55, project="e/f",
                  status="completed",
                  started_at=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat())
        state: dict[str, Any] = {
            "recall_ticket_id": 55,
            "recall_project": "e/f",
            # 2024-03-31T23:00:00+05:00  →  2024-04-01T04:00:00+00:00 UTC
            "recall_since": "2024-03-31T23:00:00+05:00",
        }
        result = DoRecallPriorRunsStep().run(state, profiles=[])
        assert result.outcome == "success"
        assert state["recall_prior_runs"][0]["run_id"] == "o1"

    def test_rejects_malformed_since(self, temp_db: GameplanDB) -> None:
        """Garbage recall_since returns infra-failure with a clear message."""
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        state: dict[str, Any] = {
            "recall_ticket_id": 1,
            "recall_project": "a/b",
            "recall_since": "not-a-date",
        }
        result = DoRecallPriorRunsStep().run(state, profiles=[])
        assert result.outcome == "infra-failure"
        assert "recall_since is not a valid ISO 8601 timestamp" in state.get(
            "recall_error", ""
        )

    def test_accepts_naive_datetime_object(self, temp_db: GameplanDB) -> None:
        """A naive datetime object (not string) passed as recall_since
        is also treated as UTC and does NOT raise TypeError.

        This was the second gap: the string path was fixed but the
        datetime-object path was not normalized.
        """
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        _seed_run(
            temp_db, run_id="ndt1", ticket_id=88, project="g/h",
            status="completed",
            started_at=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
        )
        # Naive datetime — treated as UTC (not local), no TypeError
        state: dict[str, Any] = {
            "recall_ticket_id": 88,
            "recall_project": "g/h",
            "recall_since": datetime(2024, 1, 1),  # naive datetime object
        }
        result = DoRecallPriorRunsStep().run(state, profiles=[])
        assert result.outcome in ("success", "failure")

    def test_accepts_tz_aware_datetime_object(self, temp_db: GameplanDB) -> None:
        """A tz-aware datetime object is converted to UTC for comparison."""
        from gameplan.steps.do_recall_prior_runs import DoRecallPriorRunsStep
        _seed_run(
            temp_db, run_id="adt1", ticket_id=66, project="i/j",
            status="completed",
            started_at=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
        )
        # UTC-aware datetime — converted to UTC (already is UTC, but safe)
        state: dict[str, Any] = {
            "recall_ticket_id": 66,
            "recall_project": "i/j",
            "recall_since": datetime(2024, 1, 1, tzinfo=timezone.utc),
        }
        result = DoRecallPriorRunsStep().run(state, profiles=[])
        assert result.outcome == "success"
        assert state["recall_prior_runs"][0]["run_id"] == "adt1"


class TestNormalizeDatetime:
    """Unit tests for _normalize_datetime and _parse_since helpers."""

    def test_naive_datetime_is_treated_as_utc(self) -> None:
        """Naive datetime → UTC (not local). Deterministic."""
        from gameplan.steps.do_recall_prior_runs import _normalize_datetime
        result = _normalize_datetime(datetime(2024, 1, 1))
        assert result == datetime(2024, 1, 1, 0, 0, 0, tzinfo=timezone.utc)

    def test_utc_aware_datetime_is_preserved(self) -> None:
        """UTC-aware datetime → UTC (no conversion needed)."""
        from gameplan.steps.do_recall_prior_runs import _normalize_datetime
        result = _normalize_datetime(datetime(2024, 1, 1, 12, 30, 0, tzinfo=timezone.utc))
        assert result == datetime(2024, 1, 1, 12, 30, 0, tzinfo=timezone.utc)

    def test_offset_aware_datetime_is_converted_to_utc(self) -> None:
        """Non-UTC offset → converted to UTC."""
        from gameplan.steps.do_recall_prior_runs import _normalize_datetime
        from datetime import timezone as tz
        # +05:00 offset at 14:30 local → 09:30 UTC
        result = _normalize_datetime(
            datetime(2024, 1, 1, 14, 30, 0, tzinfo=tz(timedelta(hours=5)))
        )
        assert result == datetime(2024, 1, 1, 9, 30, 0, tzinfo=timezone.utc)

    def test_parse_since_naive_string_is_utc(self) -> None:
        """Naive ISO string → UTC (not local)."""
        from gameplan.steps.do_recall_prior_runs import _parse_since
        result = _parse_since("2024-01-01")
        assert result == datetime(2024, 1, 1, 0, 0, 0, tzinfo=timezone.utc)

    def test_parse_since_z_suffix_is_utc(self) -> None:
        """Z-suffix ISO string → UTC (preserved)."""
        from gameplan.steps.do_recall_prior_runs import _parse_since
        result = _parse_since("2024-01-01T12:30:00Z")
        assert result == datetime(2024, 1, 1, 12, 30, 0, tzinfo=timezone.utc)

    def test_parse_since_offset_converted_to_utc(self) -> None:
        """Offset-aware ISO string → UTC."""
        from gameplan.steps.do_recall_prior_runs import _parse_since
        result = _parse_since("2024-01-01T14:30:00+05:00")
        assert result == datetime(2024, 1, 1, 9, 30, 0, tzinfo=timezone.utc)

    def test_parse_since_rejects_malformed(self) -> None:
        """Malformed string raises ValueError."""
        from gameplan.steps.do_recall_prior_runs import _parse_since
        import pytest
        with pytest.raises(ValueError, match="recall_since is not a valid ISO 8601 timestamp"):
            _parse_since("not-a-date")


# ---------------------------------------------------------------------
# Step info integration
# ---------------------------------------------------------------------


class TestStepInfo:
    """The new state keys should appear in `gameplan step info
    do_recall_prior_runs` so operators can wire them in YAML
    without reading source.
    """

    def test_parameters_listed(self) -> None:
        from gameplan.step_info import step_info
        info = step_info("do_recall_prior_runs")
        for key in (
            "recall_ticket_id",
            "recall_project",
            "recall_match_strategy",
            "recall_branch",
            "recall_limit",
            "recall_status_filter",
            "recall_min_steps",
            "recall_since",
        ):
            assert key in info.parameters, f"missing parameter {key}"
