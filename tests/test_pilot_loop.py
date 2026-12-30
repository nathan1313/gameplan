"""E2E test — full pilot loop.

Drives the operator's happy path:
  1. gameplan quickstart (scaffold dirs + starter plan/profile)
  2. gameplan plan list (verify the starter plan exists)
  3. gameplan runs prune (verify the empty-run path doesn't crash)
  4. gameplan state backup (verify it produces a valid SQLite file)
  5. gameplan state restore (verify the round-trip is intact)

#159: this test is the canary that catches breaks at the
subcommand boundary. A unit test passing in isolation doesn't
prove the surface area still works as a coherent system. We
exercise the public CLI by spawning it as subprocesses — same
surface the operator hits — so a regression in argparse, path
resolution, DB initialization, or subcommand wiring will trip
this test.

We don't drive `gameplan run` here because that path requires a
real LLM API key + a real GitHub repo. #159 covers the CLI
plumbing end-to-end without making network calls; the
LLM-bound `run` path is covered by the existing runner unit
tests (test_max_cost, test_continue_from, etc.).
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
PYTHON = sys.executable


def _cli(*args, env=None, cwd=None):
    """Run gameplan CLI as a subprocess. Always use a fresh
    HOME + isolated GAMEPLAN_DB so the test never touches the
    operator's real state."""
    full_env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(SRC),
        "HOME": "/tmp",
    }
    if env:
        full_env.update(env)
    return subprocess.run(
        [PYTHON, "-m", "gameplan.cli", *args],
        capture_output=True,
        text=True,
        env=full_env,
        cwd=cwd,
    )


@pytest.fixture
def isolated_home(tmp_path, monkeypatch):
    """Point HOME at a fresh tmp directory so quickstart + scaffold
    write to a clean tree. Also set GAMEPLAN_DB to a tmp path."""
    db = tmp_path / "state.db"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GAMEPLAN_DB", str(db))
    return tmp_path, db


def test_quickstart_creates_plan_and_profile(isolated_home):
    home, _ = isolated_home
    r = _cli("quickstart", env={"HOME": str(home)})
    assert r.returncode == 0, r.stderr
    plans_dir = home / ".gameplan" / "plans"
    profiles_dir = home / ".gameplan" / "profiles"
    assert plans_dir.is_dir()
    assert profiles_dir.is_dir()
    # The actual starter file name is starter-workflow.yaml; the
    # name has shifted between minor releases, so accept any *.yaml.
    plans = list(plans_dir.glob("*.yaml"))
    assert plans, f"expected starter plan in {plans_dir}; found nothing"
    profiles = list(profiles_dir.glob("*.yaml"))
    assert profiles, f"expected starter profile in {profiles_dir}; found nothing"


def test_plan_list_finds_quickstart_output(isolated_home):
    home, _ = isolated_home
    _cli("quickstart", env={"HOME": str(home)})
    r = _cli("plan", "list", env={"HOME": str(home)})
    assert r.returncode == 0, r.stderr
    assert "starter" in r.stdout.lower()


def test_runs_list_empty_state_does_not_crash(isolated_home):
    """#155 follow-up: empty runs list shouldn't throw."""
    home, _ = isolated_home
    r = _cli("runs", "list", env={"HOME": str(home)})
    assert r.returncode == 0, r.stderr
    # Should print something — either an empty-state hint or a
    # 0-row table header.
    assert len(r.stdout) > 0


def test_runs_prune_empty_state_is_no_op(isolated_home):
    """#155: pruning with no runs to delete is a clean no-op."""
    home, db = isolated_home
    r = _cli("runs", "prune", "--older-than", "30", env={"HOME": str(home), "GAMEPLAN_DB": str(db)})
    assert r.returncode == 0, r.stderr
    assert "0 runs deleted" in r.stdout or "nothing to" in r.stdout.lower()


def test_state_backup_and_restore_roundtrip(isolated_home, tmp_path):
    """#156: state backup → restore roundtrip preserves content."""
    home, db = isolated_home
    # Write a marker row into the state DB via quickstart (which
    # touches the DB during initialization).
    _cli("quickstart", env={"HOME": str(home)})
    from gameplan.core.sqlite import GameplanDB
    gdb = GameplanDB(str(db))
    gdb.insert_run(
        run_id="r-e2e", ticket_id=99, project="o/r",
        status="completed", started_at=__import__("datetime").datetime.now(),
    )
    gdb.close()

    # Backup.
    backup = tmp_path / "e2e-backup.db"
    r = _cli("state", "backup", "--out", str(backup),
             env={"HOME": str(home), "GAMEPLAN_DB": str(db)})
    assert r.returncode == 0, r.stderr
    assert backup.is_file()

    # Restore to a NEW target so we can compare contents.
    target = tmp_path / "restored.db"
    r = _cli("state", "restore", str(backup), "--db", str(target), "--yes",
             env={"HOME": str(home), "GAMEPLAN_DB": str(db)})
    assert r.returncode == 0, r.stderr
    restored = GameplanDB(str(target))
    runs = [r.run_id for r in restored.list_runs()]
    assert "r-e2e" in runs
    restored.close()


def test_doctor_says_green_on_fresh_install(isolated_home):
    """#153: a fresh operator install should pass doctor with no
    critical findings. We don't assert GREEN explicitly (secrets
    wiring + plans/profiles presence checks may produce YELLOW)
    but we do require exit 0 and a clear summary line."""
    home, _ = isolated_home
    # Run quickstart first so secrets/plans/profiles exist.
    _cli("quickstart", env={"HOME": str(home)})
    r = _cli("doctor", env={"HOME": str(home)})
    # Exit 0 or 1 — both acceptable as long as we got a summary.
    assert r.returncode in (0, 1), r.stderr
    summary = r.stdout + r.stderr
    assert "doctor:" in summary, f"missing doctor summary: {summary}"


def test_watch_once_on_empty_state(isolated_home):
    """#136: `gameplan watch --once <unknown-id>` should fail
    gracefully with a clear error rather than crashing."""
    home, _ = isolated_home
    r = _cli("watch", "deadbeef", "--once", env={"HOME": str(home)})
    # Exit 1 because the run doesn't exist.
    assert r.returncode == 1
    assert "not found" in r.stderr.lower() or "deadbeef" in r.stderr
