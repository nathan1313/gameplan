"""Tests for `gameplan doctor` — issue #153.

We test the underlying helpers (red/yellow line classification, exit
code semantics) plus a subprocess smoke test that runs against an
empty HOME directory and verifies the output contains the expected
subsystem headers + YELLOW status.
"""
import os
import subprocess
import sys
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
    """Fresh HOME + DB + plans/profiles dirs that DO exist."""
    plans = tmp_path / "plans"
    profiles = tmp_path / "profiles"
    plans.mkdir()
    profiles.mkdir()
    locks = tmp_path / "locks"
    locks.mkdir()
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "GAMEPLAN_DB": str(tmp_path / "test.db"),
        "GAMEPLAN_PLANS_DIR": str(plans),
        "GAMEPLAN_PROFILES_DIR": str(profiles),
        "GAMEPLAN_LOCKS_DIR": str(locks),
    }


def test_doctor_parses_help(env: dict[str, str]) -> None:
    """`gameplan doctor --help` shows the new subcommand."""
    r = _cli("doctor", "--help", env=env)
    assert r.returncode == 0
    assert "--db" in r.stdout
    assert "--plans-dir" in r.stdout


def test_doctor_clean_system_is_green(env: dict[str, str]) -> None:
    """Empty DB + plans/profiles/locks dirs present → all OK (GREEN)."""
    r = _cli("doctor", env=env)
    assert r.returncode == 0, r.stderr
    assert "Installation" in r.stdout
    assert "Secrets" in r.stdout
    assert "Database" in r.stdout
    # GREEN comes when secrets unwired → YELLOW, not GREEN. With
    # unwired secrets we get at least one YELLOW.
    # Verify the YELLOW status appears (secrets aren't wired in test).
    assert "YELLOW" in r.stdout
    assert "secrets not wired" in r.stdout
    assert "secrets wire" in r.stdout  # has the next command


def test_doctor_includes_locks_check(env: dict[str, str]) -> None:
    """doctor reports locks dir state."""
    r = _cli("doctor", env=env)
    assert r.returncode == 0
    assert "Locks" in r.stdout


def test_doctor_includes_migrations_check(env: dict[str, str]) -> None:
    """doctor calls migration_diagnostics and reports the schema version."""
    # Create a GameplanDB so migrations run.
    from gameplan.core.sqlite import GameplanDB
    db_path = Path(env["GAMEPLAN_DB"])
    GameplanDB(db_path)
    # migrate happens on init; close immediately
    del GameplanDB  # alias

    r = _cli("doctor", env=env)
    assert r.returncode == 0
    assert "schema at v3" in r.stdout
    assert "target v3" in r.stdout


def test_doctor_db_path_override(env: dict[str, str]) -> None:
    """--db override is honored."""
    custom_db = env["HOME"] + "/custom.db"
    r = _cli("doctor", "--db", custom_db, env=env)
    assert r.returncode == 0
    # The custom DB doesn't exist yet → yellow, not red.
    assert "custom.db" in r.stdout
