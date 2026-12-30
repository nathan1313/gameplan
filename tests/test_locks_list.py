"""Tests for `gameplan locks list` — issue #135.

The empty state previously printed "(no active locks)" which read
as "nothing happened" rather than "system is healthy." New spec:
explicit "0 active locks — system is healthy." line plus a
`--stale` filter that surfaces dead-PID or >1h-old locks.
"""

from pathlib import Path

import pytest

from gameplan.cli import main as cli_main


def _run(argv: list[str]) -> tuple[int, str]:
    """Invoke the CLI entrypoint and capture stdout.

    `cli_main` takes a list of argv-style strings (no sys.argv).
    Returns (returncode, captured_stdout).
    """
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        try:
            rc = cli_main(argv)
        except SystemExit as e:
            rc = e.code if isinstance(e.code, int) else 1
    return rc or 0, buf.getvalue()


def test_locks_list_empty_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When no lock files exist, print the healthy-empty message."""
    # Point DEFAULT_LOCKS_DIR at an empty tmp dir so we don't pollute
    # the real ~/.gameplan/locks or interfere with other tests.
    from gameplan.core import lockfile

    monkeypatch.setattr(lockfile, "DEFAULT_LOCKS_DIR", tmp_path)
    rc, out = _run(["locks", "list"])
    assert rc == 0
    assert "0 active locks" in out
    assert "system is healthy" in out


def test_locks_list_with_live_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With a live lockfile present, list it."""
    from gameplan.core import lockfile

    monkeypatch.setattr(lockfile, "DEFAULT_LOCKS_DIR", tmp_path)
    # A live lock is one whose PID is the current process.
    lock = lockfile.Lockfile(project="nathan1313-gameplan", ticket_id=42, locks_dir=tmp_path)
    lock.acquire(run_id="test-run")
    try:
        rc, out = _run(["locks", "list"])
        assert rc == 0
        assert "1 active lock" in out
        assert "nathan1313-gameplan--autofix-42.lock" in out
    finally:
        lock.release()


def test_locks_list_stale_only_filters_out_live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`--stale` only shows locks that are stale; live ones are hidden."""
    from gameplan.core import lockfile

    monkeypatch.setattr(lockfile, "DEFAULT_LOCKS_DIR", tmp_path)
    live = lockfile.Lockfile(project="nathan1313-gameplan", ticket_id=1, locks_dir=tmp_path)
    live.acquire(run_id="test-run")
    try:
        # A stale lock = PID that doesn't exist + old created_at.
        stale = lockfile.Lockfile(project="nathan1313-gameplan", ticket_id=2, locks_dir=tmp_path)
        stale_path = tmp_path / "nathan1313-gameplan--autofix-2.lock"
        stale_path.write_text(
            '{"pid": 999999, "created_at": "2020-01-01T00:00:00", "project": "nathan1313-gameplan", "ticket_id": 2}'
        )

        rc, out = _run(["locks", "list", "--stale"])
        assert rc == 0
        assert "nathan1313-gameplan--autofix-2.lock" in out
        assert "nathan1313-gameplan--autofix-1.lock" not in out
        assert "(stale)" in out
    finally:
        live.release()


def test_locks_list_stale_only_with_no_stale(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`--stale` with no stale locks prints the live-only message."""
    from gameplan.core import lockfile

    monkeypatch.setattr(lockfile, "DEFAULT_LOCKS_DIR", tmp_path)
    live = lockfile.Lockfile(project="nathan1313-gameplan", ticket_id=1, locks_dir=tmp_path)
    live.acquire(run_id="test-run")
    try:
        rc, out = _run(["locks", "list", "--stale"])
        assert rc == 0
        assert "0 stale locks" in out
        assert "all held locks are live" in out
    finally:
        live.release()
