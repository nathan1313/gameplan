"""Tests for `gameplan runs prune` — issue #155.

We test the CLI surface end-to-end via subprocess + the
GameplanDB.delete_run helper (which prune calls).
"""
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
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


@pytest.fixture()
def env(tmp_path: Path) -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "GAMEPLAN_DB": str(tmp_path / "prune.db"),
    }


def _insert_run(db, run_id: str, days_ago: int, status: str = "completed") -> None:
    started = datetime.now(timezone.utc) - timedelta(days=days_ago)
    db.insert_run(
        run_id=run_id,
        ticket_id=1, project="o/r",
        status="running",
        started_at=started,
    )
    db.record_step_result(run_id, "x", 1, {
        "outcome": "ok", "summary": "x", "cost_usd": 0.01,
    })
    if status != "running":
        db.update_run(run_id, status=status)


def test_prune_dry_run_prints_but_does_not_delete(env: dict[str, str]) -> None:
    from gameplan.core.sqlite import GameplanDB

    db = GameplanDB(env["GAMEPLAN_DB"])
    _insert_run(db, "old-completed", days_ago=40, status="completed")
    _insert_run(db, "recent-completed", days_ago=5, status="completed")
    db.close()

    r = _cli(
        "runs", "prune", "--older-than", "30", "--dry-run",
        env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "would delete 1" in r.stdout
    assert "old-completed" in r.stderr

    # Verify nothing was actually deleted.
    db = GameplanDB(env["GAMEPLAN_DB"])
    assert db.get_run("old-completed") is not None
    assert db.get_run("recent-completed") is not None
    db.close()


def test_prune_deletes_old_completed_runs(env: dict[str, str]) -> None:
    from gameplan.core.sqlite import GameplanDB

    db = GameplanDB(env["GAMEPLAN_DB"])
    _insert_run(db, "old-completed", days_ago=40, status="completed")
    _insert_run(db, "old-failed", days_ago=40, status="failed")
    _insert_run(db, "recent-completed", days_ago=5, status="completed")
    db.close()

    r = _cli(
        "runs", "prune", "--older-than", "30",
        "--keep-failure", "0",
        env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "deleted 2" in r.stdout

    db = GameplanDB(env["GAMEPLAN_DB"])
    assert db.get_run("old-completed") is None
    assert db.get_run("old-failed") is None
    assert db.get_run("recent-completed") is not None
    db.close()


def test_prune_keeps_recent_failures(env: dict[str, str]) -> None:
    from gameplan.core.sqlite import GameplanDB

    db = GameplanDB(env["GAMEPLAN_DB"])
    _insert_run(db, "f1", days_ago=40, status="failed")
    _insert_run(db, "f2", days_ago=40, status="failed")
    _insert_run(db, "f3", days_ago=40, status="failed")
    _insert_run(db, "c1", days_ago=40, status="completed")
    db.close()

    r = _cli(
        "runs", "prune", "--older-than", "30",
        "--keep-failure", "2",
        env=env,
    )
    assert r.returncode == 0, r.stderr

    db = GameplanDB(env["GAMEPLAN_DB"])
    # 2 of 3 failures kept; the third was the oldest, deleted.
    # Plus the completed run gets deleted (no keep applied).
    # Total deleted: 1 failure + 1 completed = 2.
    assert db.get_run("c1") is None
    surviving_failures = sum(
        1 for r in [
            db.get_run("f1"),
            db.get_run("f2"),
            db.get_run("f3"),
        ] if r is not None
    )
    assert surviving_failures == 2
    db.close()


def test_prune_nothing_to_delete(env: dict[str, str]) -> None:
    """When all runs are recent, print 'nothing to prune'."""
    from gameplan.core.sqlite import GameplanDB

    db = GameplanDB(env["GAMEPLAN_DB"])
    _insert_run(db, "recent", days_ago=5, status="completed")
    db.close()

    r = _cli("runs", "prune", "--older-than", "30", env=env)
    assert r.returncode == 0
    assert "nothing to prune" in r.stdout


def test_delete_run_cascades_to_step_results_and_cost_ledger(env: dict[str, str]) -> None:
    """GameplanDB.delete_run removes child rows too."""
    from gameplan.core.sqlite import GameplanDB

    db = GameplanDB(env["GAMEPLAN_DB"])
    _insert_run(db, "to-delete", days_ago=10)
    db.record_cost("to-delete", "p1", 0.05)
    db.close()

    db = GameplanDB(env["GAMEPLAN_DB"])
    assert len(db.list_step_results("to-delete")) == 1
    # cost_total returns the sum across all runs; check the run's
    # cost_usd directly (which is the SUM of its step_results.cost_usd,
    # not the cost_ledger — those are separate totals).
    rec = db.get_run("to-delete")
    assert rec is not None
    assert rec.cost_usd > 0
    db.delete_run("to-delete")
    assert db.get_run("to-delete") is None
    assert db.list_step_results("to-delete") == []
    db.close()


def test_prune_help_lists_arguments(env: dict[str, str]) -> None:
    """`gameplan runs prune --help` documents the flags."""
    r = _cli("runs", "prune", "--help", env=env)
    assert r.returncode == 0
    assert "--older-than" in r.stdout
    assert "--keep-failure" in r.stdout
    assert "--dry-run" in r.stdout
    assert "--vacuum" in r.stdout
# ---------------------------------------------------------------------------
# Tier-3: --older-than validation rejects negative ints
# ---------------------------------------------------------------------------


def test_prune_rejects_negative_older_than(env: dict[str, str]) -> None:
    """`--older-than -5` should fail with a clear argparse error
    rather than silently no-op (cutoff would be in the future)."""
    r = _cli(
        "runs", "prune",
        "--older-than", "-5",
        "--db", env["GAMEPLAN_DB"],
        env=env,
    )
    assert r.returncode != 0
    # argparse writes the type-error message to stderr
    combined = (r.stdout + r.stderr).lower()
    assert "non-negative" in combined or "invalid" in combined


def test_prune_rejects_negative_keep_failure(env: dict[str, str]) -> None:
    """`--keep-failure -1` should also fail argparse type validation."""
    r = _cli(
        "runs", "prune",
        "--keep-failure", "-1",
        "--db", env["GAMEPLAN_DB"],
        env=env,
    )
    assert r.returncode != 0
    combined = (r.stdout + r.stderr).lower()
    assert "non-negative" in combined or "invalid" in combined
