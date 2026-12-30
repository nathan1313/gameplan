"""Tests for `gameplan secrets wire|check` — issue #163.

Mirrors the v2 GUI's `wireSecrets`/`checkSecrets` Tauri commands
(v2/src-tauri/src/commands.rs:236) so CLI and GUI agree on what
"secrets wired" means.

Each test runs the CLI as a subprocess against a freshly-built
HOME directory so we never touch the operator's real `~/.gameplan/`.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"


def _python() -> str:
    venv = REPO_ROOT.parent / "venv" / "bin" / "python"
    if not venv.exists():
        venv = REPO_ROOT / "venv" / "bin" / "python"
    return str(venv) if venv.exists() else sys.executable


def _cli(*args: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    """Invoke the CLI as a subprocess with PYTHONPATH pointing at src/.

    When pytest runs from the parent repo (default), this resolves the
    upstream venv at REPO_ROOT/venv and adds REPO_ROOT/src to PYTHONPATH.
    When pytest runs from inside the worktree itself, REPO_ROOT is the
    worktree and we still get a clean venv/src layout.
    """
    e = {**env, "PYTHONPATH": str(SRC)}
    return subprocess.run(
        [str(_python()), "-m", "gameplan.cli", *args],
        capture_output=True,
        text=True,
        env=e,
        timeout=30,
    )


@pytest.fixture()
def home_dir(tmp_path: Path) -> Path:
    """Fresh HOME; never the operator's real ~/.gameplan."""
    return tmp_path


@pytest.fixture()
def secrets_file(home_dir: Path) -> Path:
    """An absolute, readable secrets file the operator owns."""
    src = home_dir / "my-secrets.env"
    src.write_text(
        "OPENAI_API_KEY=sk-test-abc\n"
        "ANTHROPIC_API_KEY=sk-ant-test-xyz\n"
    )
    return src


@pytest.fixture()
def env(home_dir: Path) -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(home_dir),
    }


# ---------------------------------------------------------------------------
# argparse / help surface
# ---------------------------------------------------------------------------


def test_secrets_subcommand_registered(env: dict[str, str]) -> None:
    """`gameplan secrets --help` shows wire + check subcommands."""
    r = _cli("secrets", "--help", env=env)
    assert r.returncode == 0, r.stderr
    assert "wire" in r.stdout
    assert "check" in r.stdout


def test_secrets_requires_subcommand(env: dict[str, str]) -> None:
    """`gameplan secrets` with no subcommand exits non-zero (required=True)."""
    r = _cli("secrets", env=env)
    assert r.returncode != 0
    assert "secrets_cmd" in r.stderr or "required" in r.stderr.lower()


def test_secrets_wire_help_mentions_force(env: dict[str, str]) -> None:
    """`gameplan secrets wire --help` documents the --force flag."""
    r = _cli("secrets", "wire", "--help", env=env)
    assert r.returncode == 0
    assert "--force" in r.stdout


# ---------------------------------------------------------------------------
# `secrets check` — read-only
# ---------------------------------------------------------------------------


def test_check_unwired_returns_1(env: dict[str, str], home_dir: Path) -> None:
    """When nothing is wired, `check` exits 1 and prints the hint."""
    r = _cli("secrets", "check", env=env)
    assert r.returncode == 1
    assert "wired: false" in r.stderr
    assert "gameplan secrets wire" in r.stderr
    # And the path it's looking at is under our tmp HOME, not the real user home directory.
    assert str(home_dir) in r.stderr


def test_check_wired_returns_0(
    env: dict[str, str], secrets_file: Path
) -> None:
    """After `wire`, `check` exits 0 and reports the resolved target."""
    wire = _cli("secrets", "wire", str(secrets_file), env=env)
    assert wire.returncode == 0, wire.stderr

    r = _cli("secrets", "check", env=env)
    assert r.returncode == 0, r.stderr
    assert "wired: true" in r.stdout
    # The resolved symlink target should include our secrets file path.
    assert str(secrets_file.resolve()) in r.stdout


def test_check_regular_file_wired_returns_0(
    env: dict[str, str], home_dir: Path
) -> None:
    """A real file (not a symlink) at ~/.gameplan/.env.secrets also counts."""
    gp = home_dir / ".gameplan"
    gp.mkdir()
    real = gp / ".env.secrets"
    real.write_text("OPENAI_API_KEY=sk-direct\n")

    r = _cli("secrets", "check", env=env)
    assert r.returncode == 0, r.stderr
    assert "wired: true" in r.stdout


# ---------------------------------------------------------------------------
# `secrets wire` — validation
# ---------------------------------------------------------------------------


def test_wire_relative_path_rejected(
    env: dict[str, str], secrets_file: Path
) -> None:
    """A relative <path> is rejected — we need an absolute source."""
    r = _cli("secrets", "wire", "relative/path.env", env=env)
    assert r.returncode == 2
    assert "absolute" in r.stderr.lower()


def test_wire_nonexistent_path_rejected(env: dict[str, str]) -> None:
    """<path> must exist."""
    r = _cli(
        "secrets", "wire", "/nonexistent/path/to/.env", env=env
    )
    assert r.returncode == 2
    assert "does not exist" in r.stderr.lower()


def test_wire_directory_rejected(env: dict[str, str], home_dir: Path) -> None:
    """<path> must be a file, not a directory."""
    r = _cli("secrets", "wire", str(home_dir), env=env)
    assert r.returncode == 2
    assert "not a file" in r.stderr.lower()


def test_wire_unreadable_file_rejected(
    env: dict[str, str], home_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """<path> must be readable by the current user."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root bypasses file permissions")
    unreadable = home_dir / "locked.env"
    unreadable.write_text("OPENAI_API_KEY=x\n")
    unreadable.chmod(0o000)
    try:
        r = _cli("secrets", "wire", str(unreadable), env=env)
        assert r.returncode == 2
        assert "not readable" in r.stderr.lower()
    finally:
        unreadable.chmod(0o600)  # so tmp_path cleanup can remove it


def test_wire_creates_gameplan_dir(
    env: dict[str, str], secrets_file: Path, home_dir: Path
) -> None:
    """`wire` creates ~/.gameplan/ if it doesn't already exist."""
    r = _cli("secrets", "wire", str(secrets_file), env=env)
    assert r.returncode == 0, r.stderr
    assert (home_dir / ".gameplan").is_dir()
    assert (home_dir / ".gameplan" / ".env.secrets").is_symlink()


# ---------------------------------------------------------------------------
# `secrets wire` — symlink + force semantics
# ---------------------------------------------------------------------------


def test_wire_creates_symlink_pointing_at_source(
    env: dict[str, str], secrets_file: Path, home_dir: Path
) -> None:
    """The symlink at ~/.gameplan/.env.secrets → <source>."""
    r = _cli("secrets", "wire", str(secrets_file), env=env)
    assert r.returncode == 0, r.stderr

    link = home_dir / ".gameplan" / ".env.secrets"
    assert link.is_symlink()
    assert link.resolve() == secrets_file.resolve()


def test_wire_reports_status_on_stderr(
    env: dict[str, str], secrets_file: Path
) -> None:
    """Per spec: `wire` prints the resulting symlink status to stderr."""
    r = _cli("secrets", "wire", str(secrets_file), env=env)
    assert r.returncode == 0
    assert "secrets-wire:" in r.stderr
    assert "->" in r.stderr
    assert str(secrets_file.resolve()) in r.stderr


def test_wire_loads_keys_into_env(
    env: dict[str, str], secrets_file: Path
) -> None:
    """After `wire`, the CLI re-runs _load_secrets() so subsequent
    subcommands in the same process see the new keys."""
    r = _cli("secrets", "wire", str(secrets_file), env=env)
    assert r.returncode == 0
    # The "loaded N key(s)" line is our visible confirmation that
    # _load_secrets() was re-invoked.
    assert "loaded 2 key(s)" in r.stderr
    assert "OPENAI_API_KEY" in r.stderr
    assert "ANTHROPIC_API_KEY" in r.stderr


def test_wire_refuses_to_clobber_existing_symlink(
    env: dict[str, str], secrets_file: Path, home_dir: Path
) -> None:
    """Without --force, a re-wire over an existing symlink is rejected."""
    first = _cli("secrets", "wire", str(secrets_file), env=env)
    assert first.returncode == 0, first.stderr

    # Create a second secrets file pointing somewhere different.
    other = home_dir / "other.env"
    other.write_text("OPENAI_API_KEY=sk-other\n")

    r = _cli("secrets", "wire", str(other), env=env)
    assert r.returncode == 1
    assert "already exists" in r.stderr.lower()
    assert "--force" in r.stderr

    # And the existing symlink was NOT replaced.
    link = home_dir / ".gameplan" / ".env.secrets"
    assert link.resolve() == secrets_file.resolve()


def test_wire_force_replaces_existing_symlink(
    env: dict[str, str], secrets_file: Path, home_dir: Path
) -> None:
    """With --force, the existing symlink is replaced atomically."""
    _cli("secrets", "wire", str(secrets_file), env=env)

    other = home_dir / "other.env"
    other.write_text("OPENAI_API_KEY=sk-other\n")

    r = _cli("secrets", "wire", "--force", str(other), env=env)
    assert r.returncode == 0, r.stderr

    link = home_dir / ".gameplan" / ".env.secrets"
    assert link.resolve() == other.resolve()


# ---------------------------------------------------------------------------
# integration: doctor hint should now point at a real command
# ---------------------------------------------------------------------------


def test_doctor_hint_uses_existing_command(
    env: dict[str, str], home_dir: Path
) -> None:
    """Regression for C2: `gameplan doctor`'s hint must reference a
    command that actually exists. After wiring, doctor should go GREEN
    for the Secrets subsystem; before, it prints the hint that C2 said
    referenced a nonexistent command."""
    # Before wiring: doctor emits the wire hint.
    pre = _cli("doctor", env=env)
    assert pre.returncode == 0, pre.stderr
    assert "secrets wire" in pre.stdout
    # And the command the hint points at must parse cleanly.
    help_after_hint = _cli("secrets", "wire", "--help", env=env)
    assert help_after_hint.returncode == 0

    # After wiring: doctor should report Secrets as OK.
    src = home_dir / ".env"
    src.write_text("OPENAI_API_KEY=sk-x\n")
    wire = _cli("secrets", "wire", str(src), env=env)
    assert wire.returncode == 0, wire.stderr

    post = _cli("doctor", env=env)
    assert post.returncode == 0
    assert "Secrets" in post.stdout
    # Doctor's Secrets line is now GREEN (no YELLOW for secrets anymore).
    secrets_section = post.stdout.split("Secrets", 1)[1].split("Database", 1)[0]
    assert "YELLOW" not in secrets_section
    assert "secrets not wired" not in secrets_section
