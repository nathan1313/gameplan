"""Tests for `gameplan watch <run-id>` — issue #136."""
import os
import subprocess
import sys
import time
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
    e.pop("PYTHONPATH", None)
    e["PYTHONPATH"] = str(SRC)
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
        "GAMEPLAN_DB": str(tmp_path / "watch.db"),
    }


def test_watch_unknown_run_exits_nonzero(env: dict[str, str]) -> None:
    r = _cli("watch", "ghost-run", "--once", env=env)
    assert r.returncode == 1, r.stderr
    assert "ghost-run" in r.stderr
    assert "no run with id" in r.stderr


def test_watch_once_completed_run(env: dict[str, str]) -> None:
    from gameplan.core.sqlite import GameplanDB

    db = GameplanDB(env["GAMEPLAN_DB"])
    db.insert_run(
        run_id="r-completed",
        ticket_id=42,
        project="owner/repo",
        status="running",
        started_at=datetime(2026, 9, 20, 10, 0, 0),
        plan_name="example-quick",
    )
    # #150: record_step_result now atomically updates runs.cost_usd
    # from the sum of step_results rows. So we record the cost on
    # the step_results row, not via update_run.
    db.record_step_result(
        "r-completed", "fetch", 1,
        {"outcome": "ok", "summary": "fetched", "cost_usd": 0.0123},
    )
    # Status update is separate (it's the "run finished" signal).
    db.update_run("r-completed", status="completed")
    db.close()

    r = _cli("watch", "r-completed", "--once", env=env)
    assert r.returncode == 0, r.stderr
    assert "status=completed" in r.stdout
    assert "cost=$0.0123" in r.stdout
    assert "r-comple" in r.stdout


def test_watch_once_failed_run_exits_nonzero(env: dict[str, str]) -> None:
    from gameplan.core.sqlite import GameplanDB

    db = GameplanDB(env["GAMEPLAN_DB"])
    db.insert_run(
        run_id="r-failed",
        ticket_id=99,
        project="owner/repo",
        status="running",
        started_at=datetime(2026, 9, 20, 10, 0, 0),
    )
    db.update_run("r-failed", status="failed", cost_usd=0.0042)
    db.close()

    r = _cli("watch", "r-failed", "--once", env=env)
    assert r.returncode == 1, r.stderr
    assert "status=failed" in r.stdout


def test_watch_once_running_run_exits_nonzero(env: dict[str, str]) -> None:
    from gameplan.core.sqlite import GameplanDB

    db = GameplanDB(env["GAMEPLAN_DB"])
    db.insert_run(
        run_id="r-running",
        ticket_id=7,
        project="owner/repo",
        status="running",
        started_at=datetime(2026, 9, 20, 10, 0, 0),
    )
    db.close()

    r = _cli("watch", "r-running", "--once", env=env)
    assert r.returncode == 1
    assert "status=running" in r.stdout


def test_watch_picks_up_terminal_status(env: dict[str, str]) -> None:
    import threading
    from gameplan.core.sqlite import GameplanDB

    db = GameplanDB(env["GAMEPLAN_DB"])
    db.insert_run(
        run_id="r-flip",
        ticket_id=11,
        project="owner/repo",
        status="running",
        started_at=datetime(2026, 9, 20, 10, 0, 0),
    )
    db.close()

    def flip() -> None:
        time.sleep(0.3)
        d = GameplanDB(env["GAMEPLAN_DB"])
        d.update_run("r-flip", status="completed", cost_usd=0.05)
        d.close()

    threading.Thread(target=flip, daemon=True).start()
    r = _cli("watch", "r-flip", "--interval", "0.2", env=env)
    assert r.returncode == 0, r.stderr
    assert "status=completed" in r.stdout
    assert "terminal status: completed" in r.stdout


def test_watch_help_lists_arguments(env: dict[str, str]) -> None:
    r = _cli("watch", "--help", env=env)
    assert r.returncode == 0
    assert "run_id" in r.stdout
    assert "--interval" in r.stdout
    assert "--once" in r.stdout
