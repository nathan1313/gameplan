"""Tests for gameplan.core.state.RunState."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from gameplan.core.state import RunState


def test_run_state_defaults():
    """A fresh RunState has sensible defaults."""
    state = RunState(
        run_id="r1",
        project="example/project",
        ticket_id=573,
        started_at=datetime.now(timezone.utc),
    )
    assert state.status == "running"
    assert state.issue == {}
    assert state.branch is None
    assert state.pr_url is None
    assert state.steps == {}
    assert state.cost_usd == 0.0
    assert state.error is None


def test_run_state_step_result_default_empty():
    """step_result returns empty dict for unknown step."""
    state = RunState(
        run_id="r1", project="p", ticket_id=1,
        started_at=datetime.now(timezone.utc),
    )
    assert state.step_result("unknown") == {}


def test_run_state_record_step_result():
    """record_step_result merges dict into steps[step_id]."""
    state = RunState(
        run_id="r1", project="p", ticket_id=1,
        started_at=datetime.now(timezone.utc),
    )
    state.record_step_result("do_attempt_fix", {"outcome": "success", "branch": "iacp/autofix-1"})
    assert state.steps == {"do_attempt_fix": {"outcome": "success", "branch": "iacp/autofix-1"}}


def test_run_state_is_done():
    """is_done() returns True for completed/failed/needs_human."""
    state = RunState(
        run_id="r1", project="p", ticket_id=1,
        started_at=datetime.now(timezone.utc),
    )
    assert not state.is_done()
    state.status = "completed"
    assert state.is_done()
    state.status = "failed"
    assert state.is_done()
    state.status = "needs_human"
    assert state.is_done()


def test_run_state_duration():
    """duration_seconds measures started_at to ended_at."""
    started = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    ended = datetime(2026, 1, 1, 12, 5, 30, tzinfo=timezone.utc)
    state = RunState(
        run_id="r1", project="p", ticket_id=1, started_at=started,
    )
    assert state.duration_seconds() == 0.0
    state.ended_at = ended
    assert state.duration_seconds() == 330.0


def test_run_state_overrides():
    """overrides map populated by --profile-override CLI."""
    state = RunState(
        run_id="r1", project="p", ticket_id=1,
        started_at=datetime.now(timezone.utc),
    )
    state.overrides["do_attempt_fix"] = "example-coder-fast"
    assert state.overrides["do_attempt_fix"] == "example-coder-fast"
