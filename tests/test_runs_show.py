"""Tests for gameplan.runs_show — issue #104."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from gameplan.core.sqlite import GameplanDB
from gameplan.runs_show import (
    RunShowResult,
    StepTrajectory,
    _format_duration,
    _format_dt,
    _identify_failing_step,
    build_run_show,
    format_failing_step_raw_output,
    format_run_show_text,
    get_failing_step_raw_output,
)


# -----------------------------------------------------------------
# Fixtures: real GameplanDB on a temp file
# -----------------------------------------------------------------_


@pytest.fixture
def db(tmp_path) -> GameplanDB:
    """Fresh SQLite DB per test (no shared state across tests)."""
    path = tmp_path / "test.db"
    return GameplanDB(str(path))


def _seed_completed_run(db: GameplanDB, run_id: str = "abcd1234") -> None:
    now = datetime.now(timezone.utc)
    db.insert_run(
        run_id=run_id, ticket_id=596, project="example/project",
        status="running",
        started_at=now - timedelta(minutes=28),
        plan_name="example-default",
    )
    db.update_run(
        run_id, status="completed", ended_at=now, cost_usd=0.0432,
        branch="autofix/596", pr_url="https://github.com/example/project/pull/606",
    )
    for step_id, outcome, cost in (
        ("fetch", "fetched", 0.0),
        ("code", "fixed", 0.0312),
        ("validate", "verified", 0.012),
        ("pr", "merged", 0.0),
    ):
        db.record_step_result(run_id, step_id, 1, {
            "outcome": outcome,
            "summary": f"{step_id} summary",
            "branch": "autofix/596" if step_id == "code" else None,
            "raw_output": f"raw output for {step_id}",
            "cost_usd": cost,
        })
    db.record_cost(run_id, "example-coder", 0.0312)
    db.record_cost(run_id, "example-validator", 0.012)


def _seed_failed_run(db: GameplanDB, run_id: str = "deadbeef") -> None:
    now = datetime.now(timezone.utc)
    db.insert_run(
        run_id=run_id, ticket_id=597, project="example/project",
        status="running",
        started_at=now - timedelta(minutes=10),
        plan_name="example-default",
    )
    db.update_run(
        run_id, status="needs_human", ended_at=now, cost_usd=0.015,
        error="step 'do_validate_fix': parse_miss "
              "(the model emitted OUTCOME: I verified it but the parser "
              "expects OUTCOME: verified)",
    )
    db.record_step_result(run_id, "fetch", 1, {
        "outcome": "fetched", "summary": "fetched", "raw_output": "issue body", "cost_usd": 0,
    })
    db.record_step_result(run_id, "code", 1, {
        "outcome": "fixed", "summary": "fixed", "branch": "autofix/597",
        "raw_output": "code worked", "cost_usd": 0.012,
    })
    db.record_step_result(run_id, "validate", 1, {
        "outcome": "parse_miss", "summary": "bad parse",
        "raw_output": "OUTCOME: I verified it\nREASON: looks fine to me",
        "cost_usd": 0.003,
    })
    db.record_step_result(run_id, "validate", 2, {
        "outcome": "parse_miss", "summary": "still bad",
        "raw_output": "OUTCOME: looks good\nREASON: yep",
        "cost_usd": 0.003,
    })





def _build(db: GameplanDB, run_id: str) -> RunShowResult:
    """build_run_show with a None assertion baked in — keeps the
    per-test assertions focused on shape, not None handling."""
    r = build_run_show(db, run_id)
    assert r is not None, f"no run with id {run_id!r}"
    return r

# -----------------------------------------------------------------
# build_run_show: identity + cost + trajectory
# -----------------------------------------------------------------_


def test_build_run_show_unknown_returns_none(db: GameplanDB) -> None:
    """A non-existent run_id yields None so the CLI can surface a clean error."""
    assert build_run_show(db, "does_not_exist") is None


def test_build_run_show_completed_run_includes_all_fields(db: GameplanDB) -> None:
    _seed_completed_run(db)
    result = _build(db, "abcd1234")
    assert isinstance(result, RunShowResult)
    assert result.run_id == "abcd1234"
    assert result.project == "example/project"
    assert result.ticket_id == 596
    assert result.plan_name == "example-default"
    assert result.status == "completed"
    assert result.branch == "autofix/596"
    assert result.pr_url == "https://github.com/example/project/pull/606"
    assert result.cost_usd == pytest.approx(0.0432)
    assert result.error is None
    assert result.duration_s == pytest.approx(28 * 60, abs=5)
    assert result.failing_step_id is None  # successful run, no failure


def test_build_run_show_per_profile_cost(db: GameplanDB) -> None:
    _seed_completed_run(db)
    result = _build(db, "abcd1234")
    assert "example-coder" in result.per_profile_cost
    assert "example-validator" in result.per_profile_cost
    assert result.per_profile_cost["example-coder"] == pytest.approx(0.0312)


def test_build_run_show_trajectory_groups_by_step(db: GameplanDB) -> None:
    _seed_completed_run(db)
    result = _build(db, "abcd1234")
    step_ids = [t.step_id for t in result.trajectory]
    assert step_ids == ["fetch", "code", "validate", "pr"]
    for t in result.trajectory:
        assert len(t.attempts) == 1
        assert t.last is not None
        assert t.last_outcome == t.last["outcome"]


def test_build_run_show_failed_run_aggregates_attempts(db: GameplanDB) -> None:
    _seed_failed_run(db)
    result = _build(db, "deadbeef")
    assert result.status == "needs_human"
    assert result.error is not None
    assert "parse_miss" in result.error
    # validate had 2 attempts (parse_miss twice)
    validate_traj = next(t for t in result.trajectory if t.step_id == "validate")
    assert len(validate_traj.attempts) == 2


def test_build_run_show_failed_run_identifies_failing_step_from_error(db: GameplanDB) -> None:
    """The runner's error message names the failing step class (`do_validate_fix`).
    _identify_failing_step should pull that out of the message."""
    _seed_failed_run(db)
    result = _build(db, "deadbeef")
    assert result.failing_step_id == "do_validate_fix"


def test_build_run_show_completed_run_has_no_failing_step(db: GameplanDB) -> None:
    _seed_completed_run(db)
    result = _build(db, "abcd1234")
    assert result.failing_step_id is None


# -----------------------------------------------------------------
# get_failing_step_raw_output: failing step matching
# -----------------------------------------------------------------_


def test_get_failing_step_raw_output_uses_class_name_fallback(db: GameplanDB) -> None:
    """`do_validate_fix` (class name from runner error) matches `validate` (plan id).

    For a class-name lookup with multiple failed attempts, we return
    the LAST attempt's raw_output so the operator reads the most
    recent failure (most likely the cause of needs_human).
    """
    _seed_failed_run(db)
    raw = get_failing_step_raw_output(db, "deadbeef", "do_validate_fix")
    assert raw is not None
    # The second attempt's raw_output wins.
    assert "OUTCOME: looks good" in raw


def test_get_failing_step_raw_output_returns_last_attempt(db: GameplanDB) -> None:
    """With two failed attempts, exact step_id match returns the FIRST attempt's
    raw_output (deterministic, chronological order). The substring fallback
    returns the LAST attempt's raw_output because reversed() picks the most recent.
    """
    _seed_failed_run(db)
    # Exact plan-id match: first attempt
    raw_first = get_failing_step_raw_output(db, "deadbeef", "validate")
    assert raw_first is not None
    assert "OUTCOME: I verified it" in raw_first
    # Class-name substring match: uses last-failure-fallback (reversed scan)
    raw_last = get_failing_step_raw_output(db, "deadbeef", "do_validate_fix")
    assert raw_last is not None
    assert "OUTCOME: looks good" in raw_last


def test_get_failing_step_raw_output_returns_none_when_no_rows(db: GameplanDB) -> None:
    """With no step_results at all (e.g. failure before record_step_result), returns None."""
    now = datetime.now(timezone.utc)
    db.insert_run(
        run_id="empty", ticket_id=1, project="o/r", status="running",
        started_at=now, plan_name="p",
    )
    db.update_run("empty", status="needs_human", ended_at=now, cost_usd=0,
                  error="step \'X\': parse_miss")
    # No step_results inserted.
    assert get_failing_step_raw_output(db, "empty", "X") is None


# -----------------------------------------------------------------
# format_run_show_text: text rendering
# -----------------------------------------------------------------_


def test_format_run_show_text_completed_run(db: GameplanDB) -> None:
    _seed_completed_run(db)
    result = _build(db, "abcd1234")
    text = format_run_show_text(result)
    assert "RUN abcd1234" in text
    assert "status=completed" in text
    assert "project:   example/project" in text
    assert "ticket:    #596" in text
    assert "pr_url:    https://github.com/example/project/pull/606" in text
    assert "Step trajectory" in text
    for s in ("fetch", "code", "validate", "pr"):
        assert s in text


def test_format_run_show_text_failed_run_suggests_resume(db: GameplanDB) -> None:
    _seed_failed_run(db)
    result = _build(db, "deadbeef")
    text = format_run_show_text(result)
    assert "Run error: step 'do_validate_fix': parse_miss" in text
    assert "Failing step: do_validate_fix" in text
    # The suggested fix command references the failing step.
    assert "--only-step do_validate_fix" in text
    # The trajectory marks the failed step with an x.
    assert "✗ validate" in text
    # The successful step is marked with a check.
    assert "✓ fetch" in text


def test_format_run_show_text_per_profile_cost_only_when_multi(db: GameplanDB) -> None:
    """Single-profile runs don't need a per-profile breakdown."""
    now = datetime.now(timezone.utc)
    db.insert_run(
        run_id="solo", ticket_id=1, project="o/r", status="running",
        started_at=now, plan_name="p",
    )
    db.update_run("solo", status="completed", ended_at=now, cost_usd=0.01, branch="x")
    db.record_cost("solo", "only-profile", 0.01)
    result = _build(db, "solo")
    text = format_run_show_text(result)
    assert "Per-profile cost" not in text


def test_format_failing_step_raw_output_appears(db: GameplanDB) -> None:
    _seed_failed_run(db)
    result = _build(db, "deadbeef")
    section = format_failing_step_raw_output(db, result)
    assert "## RAW OUTPUT" in section
    assert "OUTCOME: I verified it" in section or "OUTCOME: looks good" in section


def test_format_failing_step_raw_output_truncates_long_output(db: GameplanDB) -> None:
    """raw_output longer than the limit gets truncated with a marker."""
    now = datetime.now(timezone.utc)
    db.insert_run(
        run_id="long", ticket_id=1, project="o/r", status="running",
        started_at=now, plan_name="p",
    )
    db.update_run("long", status="needs_human", ended_at=now, cost_usd=0.01,
                  error="step 'X': parse_miss")
    long_raw = "X" * 5000
    db.record_step_result("long", "s1", 1, {
        "outcome": "parse_miss", "summary": "x",
        "raw_output": long_raw, "cost_usd": 0.01,
    })
    result = _build(db, "long")
    section = format_failing_step_raw_output(db, result, limit=100)
    assert "more chars" in section
    assert len(section) < 500  # truncated


def test_format_failing_step_raw_output_empty_when_no_failing(db: GameplanDB) -> None:
    _seed_completed_run(db)
    result = _build(db, "abcd1234")
    assert format_failing_step_raw_output(db, result) == ""


# -----------------------------------------------------------------
# to_dict: JSON round-trip
# -----------------------------------------------------------------_


def test_to_dict_round_trips_through_json(db: GameplanDB) -> None:
    _seed_failed_run(db)
    result = _build(db, "deadbeef")
    payload = result.to_dict()
    roundtrip = json.loads(json.dumps(payload))
    assert roundtrip["run_id"] == "deadbeef"
    assert roundtrip["status"] == "needs_human"
    assert roundtrip["failing_step_id"] == "do_validate_fix"
    # 3 step ids: fetch, code, validate (validate has 2 attempts grouped under one entry)
    assert len(roundtrip["trajectory"]) == 3
    validate_traj = next(t for t in roundtrip["trajectory"] if t["step_id"] == "validate")
    assert len(validate_traj["attempts"]) == 2


# -----------------------------------------------------------------
# Helper unit tests
# -----------------------------------------------------------------_


def test_format_duration_handles_seconds_minutes_hours() -> None:
    assert _format_duration(30) == "30s"
    assert _format_duration(90) == "1m 30s"
    assert _format_duration(3661) == "1h 01m 01s"
    assert _format_duration(None) == "—"


def test_format_dt_parses_iso_strings() -> None:
    assert "2026-09-20" in _format_dt("2026-09-20T22:00:00+00:00")
    assert _format_dt(None) == "—"
    assert _format_dt("garbage") == "—"  # gracefully handles malformed


def test_identify_failing_step_returns_none_for_completed_run(db: GameplanDB) -> None:
    _seed_completed_run(db)
    run = db.get_run("abcd1234")
    trajectory = [StepTrajectory(step_id=t.step_id, attempts=t.attempts)
                  for t in build_run_show(db, "abcd1234").trajectory]
    assert _identify_failing_step(run, trajectory) is None
