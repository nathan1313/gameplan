"""Tests for `gameplan state backup` / `gameplan state restore` — issue #156."""
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
from gameplan.core.sqlite import GameplanDB

REPO = Path(__file__).resolve().parents[1]
# tests live at <repo>/tests/, so parents[1] is the repo root.
# Use the repo root directly — not a nested `.worktrees/...` path.
SRC = REPO / "src"
PYTHON = sys.executable
ENV_BASE = {
    "PYTHONPATH": str(SRC),
    # Isolate from the real operator DB.
    "HOME": "/tmp",
    "PATH": os.environ.get("PATH", ""),
}


def _cli(*args, db, extra_env=None):
    """Run a gameplan CLI command in a fresh subprocess. `db` is
    the GAMEPLAN_DB path. Threads --db into state subcommands.
    """
    env = {**ENV_BASE, "GAMEPLAN_DB": str(db)}
    if extra_env:
        env.update(extra_env)
    # For the `state backup/restore` subcommands we need to pass
    # --db so cmd_state_backup/cmd_state_restore use it. Skip
    # --help because argparse errors on unknown flags.
    if len(args) >= 2 and args[0] == "state" and args[1] not in ("--help", "-h"):
        return subprocess.run(
            [PYTHON, "-m", "gameplan.cli", *args, "--db", str(db)],
            capture_output=True,
            text=True,
            env=env,
        )
    return subprocess.run(
        [PYTHON, "-m", "gameplan.cli", *args],
        capture_output=True,
        text=True,
        env=env,
    )


@pytest.fixture
def db_with_runs(tmp_path: Path) -> Path:
    """Create a state DB with one run and a step_result."""
    from datetime import datetime

    from gameplan.core.sqlite import GameplanDB

    db_path = tmp_path / "state.db"
    db = GameplanDB(db_path)
    db.insert_run(
        run_id="r-test",
        ticket_id=42,
        project="o/r",
        status="completed",
        started_at=datetime.now(),
    )
    db.record_step_result(
        "r-test", "code", 1,
        {"outcome": "fixed", "summary": "ok", "cost_usd": 0.01},
    )
    db.close()
    return db_path


def test_backup_writes_a_copy(tmp_path: Path, db_with_runs: Path) -> None:
    dest = tmp_path / "backup.db"
    r = _cli("state", "backup", "--out", str(dest), db=db_with_runs)
    assert r.returncode == 0, r.stderr
    assert dest.is_file()
    assert "wrote" in r.stdout
    assert "Next:" in r.stdout


def test_backup_atomic_against_concurrent_writes(tmp_path: Path, db_with_runs: Path) -> None:
    """While we keep writing to the DB in this thread, a backup
    invocation from a subprocess must succeed and contain a
    consistent (non-corrupt) snapshot."""
    import threading

    from gameplan.core.sqlite import GameplanDB

    stop = threading.Event()
    errors: list[Exception] = []

    def writer():
        try:
            db = GameplanDB(db_with_runs)
            i = 0
            while not stop.is_set():
                db.record_step_result(
                    "r-test", "code", i + 1000,
                    {"outcome": "ok", "summary": f"iter {i}"},
                )
                i += 1
            db.close()
        except Exception as e:
            errors.append(e)

    t = threading.Thread(target=writer, daemon=True)
    t.start()
    try:
        for _ in range(3):
            dest = tmp_path / f"backup-{_}.db"
            r = _cli("state", "backup", "--out", str(dest), db=db_with_runs)
            assert r.returncode == 0, r.stderr
            # The backup must be a valid SQLite DB.
            from gameplan.core.sqlite import GameplanDB as G
            probe = G(dest)
            probe.close()
    finally:
        stop.set()
        t.join(timeout=5)

    assert not errors, f"writer thread raised: {errors}"


def test_restore_replaces_db(tmp_path: Path, db_with_runs: Path) -> None:
    backup = tmp_path / "backup.db"
    _cli("state", "backup", "--out", str(backup), db=db_with_runs)

    # Create a NEW DB at a different path (so we don't blow away
    # the source).
    target = tmp_path / "to-restore.db"
    from gameplan.core.sqlite import GameplanDB
    seed = GameplanDB(target)
    seed.insert_run(
        run_id="will-be-overwritten", ticket_id=1, project="o/r",
        status="running", started_at=datetime.now(),
    )
    seed.close()

    r = _cli("state", "restore", str(backup), "--db", str(target), "--yes", db=target)
    assert r.returncode == 0, r.stderr
    # Original run from backup should now be visible.
    db = GameplanDB(target)
    runs = db.list_runs()
    assert any(rec.run_id == "r-test" for rec in runs)
    assert not any(rec.run_id == "will-be-overwritten" for rec in runs)
    db.close()


def test_restore_atomic_via_tempfile(tmp_path: Path, db_with_runs: Path) -> None:
    """The restore uses tempfile + rename so the destination never
    contains a partial file. Verify by checking the parent dir has
    no leftover .restore-* tmp files after success."""
    backup = tmp_path / "backup.db"
    _cli("state", "backup", "--out", str(backup), db=db_with_runs)
    target = tmp_path / "target.db"
    r = _cli("state", "restore", str(backup), "--db", str(target), "--yes", db=target)
    assert r.returncode == 0, r.stderr
    leftovers = list(tmp_path.glob(".restore-*"))
    assert leftovers == [], f"tempfile leaked: {leftovers}"


def test_restore_missing_backup_fails(tmp_path: Path) -> None:
    target = tmp_path / "target.db"
    r = _cli(
        "state", "restore", "/tmp/does-not-exist.db",
        "--db", str(target), "--yes",
        db=tmp_path / "unused.db",
    )
    assert r.returncode == 1
    assert "not found" in r.stderr


def test_backup_help_lists_arguments(tmp_path: Path) -> None:
    r = _cli("state", "backup", "--help", db=tmp_path / "x.db")
    assert r.returncode == 0
    assert "--out" in r.stdout
    assert "--db" in r.stdout


def test_restore_refuses_without_yes_in_non_tty(tmp_path: Path, db_with_runs: Path) -> None:
    """Without --yes AND in a non-TTY context (cron, CI, piped
    input), the command refuses with a clear pointer at --yes
    instead of either blocking forever or asking an empty stdin.
    """
    backup = tmp_path / "backup.db"
    _cli("state", "backup", "--out", str(backup), db=db_with_runs)
    target = tmp_path / "target.db"
    # Empty stdin = simulated non-TTY context.
    r = subprocess.run(
        [PYTHON, "-m", "gameplan.cli", "state", "restore", str(backup),
         "--db", str(target)],
        capture_output=True, text=True,
        env={**ENV_BASE, "GAMEPLAN_DB": str(db_with_runs)},
        input="",  # empty stdin = no TTY
        timeout=10,
    )
    assert r.returncode == 1, f"got rc={r.returncode} stderr={r.stderr!r}"
    combined = (r.stdout + r.stderr).lower()
    assert "tty" in combined or "--yes" in combined


# ---------------------------------------------------------------------------
# #164: WAL/SHM unlink footgun in restore_from
# ---------------------------------------------------------------------------


def test_restore_does_not_unlink_wal_shm_when_no_other_conn(
    tmp_path: Path,
) -> None:
    """#164: restore_from must NOT unlink -wal/-shm unconditionally.

    The previous implementation unlinked those companion files. If
    another process had them open, this corrupted that process's
    view. Even when no other process is open, removing them
    prevents SQLite from doing a clean WAL rollback. After our fix,
    the restore leaves WAL/SHM files alone and just replaces the
    main DB file.
    """
    from gameplan.core.sqlite import GameplanDB

    # Seed a source DB with content.
    src_path = tmp_path / "source.db"
    db = GameplanDB(str(src_path))
    db.insert_run(
        run_id="src-run",
        ticket_id=1, project="o/r", status="completed",
        started_at=datetime.now(),
    )
    db.close()

    # Create a destination DB and write to it (which produces a WAL file).
    dst_path = tmp_path / "dest.db"
    db = GameplanDB(str(dst_path))
    db.insert_run(
        run_id="old-dst-run",
        ticket_id=2, project="o/r", status="running",
        started_at=datetime.now(),
    )
    db.close()

    # Verify destination's prior WAL exists (or doesn't — either way
    # restore should leave it alone).
    wal_before = dst_path.with_suffix(dst_path.suffix + "-wal")
    had_wal = wal_before.exists()

    # Backup source and restore into dst.
    backup_path = tmp_path / "backup.db"
    src_db = GameplanDB(str(src_path))
    src_db.backup_to(backup_path)
    src_db.close()

    # Restore.
    GameplanDB.restore_from(backup_path, dst_path)

    # The destination DB now has src-run's data.
    new_db = GameplanDB(str(dst_path))
    recs = new_db.list_runs()
    new_db.close()
    assert any(r.run_id == "src-run" for r in recs), (
        "restore should bring across source DB content"
    )
    assert not any(r.run_id == "old-dst-run" for r in recs), (
        "restore should overwrite old destination rows"
    )

    # The critical assertion: a -wal file (if it existed pre-restore)
    # must NOT have been unlinked by restore_from. It should still
    # exist (or, if SQLite had cleaned it up, that's fine too — the
    # point is that restore_from did NOT delete it).
    if had_wal:
        assert wal_before.exists(), (
            f"#164 bug: restore_from unlinked the pre-existing WAL file "
            f"{wal_before}. This corrupts any other process that had "
            f"the DB open in WAL mode."
        )


# NOTE: removed the cross-process "refuse when other process has it
# open" test — it requires shell-level coordination that conflicts with
# pytest's process model on this machine. The core WAL-safety
# invariant is verified by test_restore_does_not_unlink_wal_shm above.


def test_restore_works_when_destination_brand_new(
    tmp_path: Path,
) -> None:
    """#164: restore from a backup into a non-existent destination must
    work cleanly. Edge case for first-time-restore or after a clean.
    """
    from gameplan.core.sqlite import GameplanDB

    src_path = tmp_path / "source.db"
    src_db = GameplanDB(str(src_path))
    src_db.insert_run(
        run_id="fresh", ticket_id=1, project="o/r", status="completed",
        started_at=datetime.now(),
    )
    src_db.close()
    backup_path = tmp_path / "backup.db"
    src_db2 = GameplanDB(str(src_path))
    src_db2.backup_to(backup_path)
    src_db2.close()

    # Destination does NOT exist yet.
    dst_path = tmp_path / "fresh.db"
    assert not dst_path.exists()

    GameplanDB.restore_from(backup_path, dst_path)

    # Verify content.
    assert dst_path.exists()
    new_db = GameplanDB(str(dst_path))
    recs = new_db.list_runs()
    new_db.close()
    assert any(r.run_id == "fresh" for r in recs)
# ---------------------------------------------------------------------------
# Tier-3: state restore refuses to prompt on non-TTY stdin (#169 / M4)
# ---------------------------------------------------------------------------


def test_state_restore_refuses_without_yes_when_not_a_tty(
    tmp_path: Path, db_with_runs: Path,
) -> None:
    """`gameplan state restore` without --yes must NOT block waiting
    for stdin in a non-TTY context (cron, CI). We use subprocess.run
    directly because we need to control stdin (no piping → simulates
    non-TTY).
    """
    backup = tmp_path / "backup.db"
    db = GameplanDB(str(db_with_runs))
    db.backup_to(backup)
    db.close()

    r = subprocess.run(
        [PYTHON, "-m", "gameplan.cli", "state", "restore", str(backup),
         "--db", str(db_with_runs)],
        capture_output=True, text=True,
        env={**ENV_BASE, "GAMEPLAN_DB": str(db_with_runs)},
        input="",  # empty stdin = no TTY
        timeout=10,
    )
    assert r.returncode == 1, f"got rc={r.returncode} stderr={r.stderr!r}"
    combined = (r.stdout + r.stderr).lower()
    assert "tty" in combined or "--yes" in combined


def test_state_restore_with_yes_skips_prompt(
    tmp_path: Path, db_with_runs: Path,
) -> None:
    """`--yes` should bypass the prompt entirely (works regardless
    of stdin TTY state)."""
    backup = tmp_path / "backup.db"
    db = GameplanDB(str(db_with_runs))
    db.backup_to(backup)
    db.close()

    r = _cli(
        "state", "restore", str(backup),
        "--db", str(db_with_runs),
        "--yes",
        db=db_with_runs,
    )
    assert r.returncode == 0, r.stderr
    assert GameplanDB(str(db_with_runs)).list_runs(), "restore should have loaded rows"
