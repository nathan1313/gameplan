"""Tests for `gameplan run --continue-from <run-id>` — issue #148.

We test the plan-truncation + state-seeding helpers in
`gameplan.resume_plan` directly (faster, no runner setup), plus
the CLI surface via `--help` smoke.
"""
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"


def _python() -> str:
    venv = REPO_ROOT / "venv" / "bin" / "python"
    return str(venv) if venv.exists() else sys.executable


def _cli(*args: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    e = {**env, "PYTHONPATH": str(SRC)}
    return subprocess.run(
        [str(_python()), "-m", "gameplan.cli", *args],
        capture_output=True,
        text=True,
        env=e,
        timeout=30,
    )


# ---------------------------------------------------------------------------
# Helper unit tests
# ---------------------------------------------------------------------------


def test_truncate_plan_drops_successful_prefix() -> None:
    """A 3-step plan where steps 1+2 succeeded → resume from step 3."""
    from gameplan.plan import Gameplan, Step
    from gameplan.resume_plan import truncate_plan_after_first_failure

    plan = Gameplan(
        name="example",
        steps=[
            Step(id="a", step="fetch_issue"),
            Step(id="b", step="attempt_fix"),
            Step(id="c", step="validate"),
        ],
    )
    outcomes = {"a": "success", "b": "success", "c": "failure"}
    new_plan, from_id = truncate_plan_after_first_failure(plan, outcomes)
    assert from_id == "c"
    assert [s.id for s in new_plan.steps] == ["c"]


def test_truncate_plan_returns_none_when_all_succeeded() -> None:
    """No failed step → resume is a no-op; helper signals None."""
    from gameplan.plan import Gameplan, Step
    from gameplan.resume_plan import truncate_plan_after_first_failure

    plan = Gameplan(
        name="example",
        steps=[Step(id="a", step="fetch_issue"), Step(id="b", step="validate")],
    )
    outcomes = {"a": "success", "b": "success"}
    new_plan, from_id = truncate_plan_after_first_failure(plan, outcomes)
    assert from_id is None


def test_truncate_plan_resumes_when_first_step_failed() -> None:
    """First step failed → resume from step 1, drop nothing."""
    from gameplan.plan import Gameplan, Step
    from gameplan.resume_plan import truncate_plan_after_first_failure

    plan = Gameplan(
        name="example",
        steps=[
            Step(id="a", step="fetch_issue"),
            Step(id="b", step="validate"),
        ],
    )
    outcomes = {"a": "failure"}
    new_plan, from_id = truncate_plan_after_first_failure(plan, outcomes)
    assert from_id == "a"
    assert [s.id for s in new_plan.steps] == ["a", "b"]


def test_truncate_plan_filters_edges_to_kept_steps() -> None:
    """Edges referencing dropped steps are filtered out."""
    from gameplan.plan import Edge, Gameplan, Step
    from gameplan.resume_plan import truncate_plan_after_first_failure

    plan = Gameplan(
        name="dag",
        steps=[
            Step(id="a", step="fetch_issue"),
            Step(id="b", step="attempt_fix"),
            Step(id="c", step="validate"),
        ],
        edges=[
            Edge(source="a", target="b"),
            Edge(source="b", target="c"),
        ],
    )
    outcomes = {"a": "success", "b": "success", "c": "failure"}
    new_plan, from_id = truncate_plan_after_first_failure(plan, outcomes)
    assert from_id == "c"
    # Only c remains; no edges reference dropped steps.
    assert [s.id for s in new_plan.steps] == ["c"]
    assert new_plan.edges == []


def test_truncate_plan_missing_outcome_resumes_from_there() -> None:
    """If a step has no recorded outcome (was never reached), resume from it."""
    from gameplan.plan import Gameplan, Step
    from gameplan.resume_plan import truncate_plan_after_first_failure

    plan = Gameplan(
        name="example",
        steps=[
            Step(id="a", step="fetch_issue"),
            Step(id="b", step="attempt_fix"),
            Step(id="c", step="validate"),
        ],
    )
    outcomes = {"a": "success"}  # b, c never recorded
    new_plan, from_id = truncate_plan_after_first_failure(plan, outcomes)
    assert from_id == "b"
    assert [s.id for s in new_plan.steps] == ["b", "c"]


def test_step_outcomes_by_id_picks_latest(tmp_path: Path) -> None:
    """Multiple attempts on one step → outcome map uses the latest id."""
    from gameplan.core.sqlite import GameplanDB
    from gameplan.resume_plan import _step_outcomes_by_id

    db = GameplanDB(str(tmp_path / "r.db"))
    db.insert_run(
        run_id="r1", ticket_id=1, project="o/r",
        status="failed", started_at=datetime.now(),
    )
    db.record_step_result("r1", "a", 1, {
        "outcome": "failure", "summary": "first try",
    })
    db.record_step_result("r1", "a", 2, {
        "outcome": "success", "summary": "got it",
    })
    db.close()

    db = GameplanDB(str(tmp_path / "r.db"))
    outcomes = _step_outcomes_by_id(db, "r1")
    assert outcomes == {"a": "success"}
    db.close()


def test_seed_state_from_run_picks_latest_summary(tmp_path: Path) -> None:
    """The seed dict uses the latest attempt's summary and carries branch."""
    from gameplan.core.sqlite import GameplanDB
    from gameplan.resume_plan import seed_state_from_run

    db = GameplanDB(str(tmp_path / "r.db"))
    db.insert_run(
        run_id="r1", ticket_id=1, project="o/r",
        status="failed", started_at=datetime.now(),
    )
    db.record_step_result("r1", "a", 1, {
        "outcome": "failure", "summary": "first-attempt-summary",
        "branch": "feat/first",
    })
    db.record_step_result("r1", "a", 2, {
        "outcome": "failure", "summary": "second-attempt-summary",
        "branch": "feat/second",
    })
    db.close()

    db = GameplanDB(str(tmp_path / "r.db"))
    seed = seed_state_from_run(db, "r1")
    assert seed["a"] == "second-attempt-summary"
    assert seed["branch"] == "feat/second"
    db.close()


def test_seed_state_empty_run_returns_empty_dict(tmp_path: Path) -> None:
    """A run with no step_results yields an empty seed dict."""
    from gameplan.core.sqlite import GameplanDB
    from gameplan.resume_plan import seed_state_from_run

    db = GameplanDB(str(tmp_path / "r.db"))
    db.insert_run(
        run_id="empty", ticket_id=1, project="o/r",
        status="running", started_at=datetime.now(),
    )
    db.close()

    db = GameplanDB(str(tmp_path / "r.db"))
    seed = seed_state_from_run(db, "empty")
    assert seed == {}
    db.close()


def test_format_resume_banner_human_readable() -> None:
    from gameplan.resume_plan import format_resume_banner

    s = format_resume_banner("two-step", "abc12345", "validate", 2)
    assert "plan=two-step" in s
    assert "run_id=abc12345" in s
    assert "from step=validate" in s
    assert "skipped 2 prior step(s)" in s


# ---------------------------------------------------------------------------
# CLI surface
# ---------------------------------------------------------------------------


def test_continue_from_flag_parses(tmp_path: Path) -> None:
    """`gameplan run --help` lists --continue-from with the issue tag."""
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "GAMEPLAN_DB": str(tmp_path / "c.db"),
    }
    r = _cli("run", "--help", env=env)
    assert r.returncode == 0
    assert "--continue-from" in r.stdout
    assert "resume" in r.stdout.lower()
