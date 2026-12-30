"""Tests for gameplan.core.lockfile."""

from __future__ import annotations

import json
import os
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from gameplan.core.lockfile import (
    DEFAULT_LOCKS_DIR,
    Lockfile,
    LockfileHeld,
    STALE_LOCK_HOURS,
)


def test_acquire_and_release_basic(tmp_locks_dir: Path):
    """Acquire writes a JSON file with our PID; release removes it."""
    lock = Lockfile(project="project", ticket_id=573, locks_dir=tmp_locks_dir)
    assert not lock.exists()
    assert lock.acquire(run_id="run-1", on_lock="fail")
    assert lock.exists()
    data = lock.read()
    assert data is not None
    assert data["pid"] == os.getpid()
    assert data["run_id"] == "run-1"
    lock.release()
    assert not lock.exists()


def test_double_acquire_fails_on_fail_policy(tmp_locks_dir: Path):
    """Second acquire on a live lock with on_lock='fail' raises."""
    a = Lockfile(project="project", ticket_id=573, locks_dir=tmp_locks_dir)
    b = Lockfile(project="project", ticket_id=573, locks_dir=tmp_locks_dir)
    assert a.acquire(run_id="run-1", on_lock="fail")
    with pytest.raises(LockfileHeld):
        b.acquire(run_id="run-2", on_lock="fail")
    a.release()


def test_double_acquire_skips_on_skip_policy(tmp_locks_dir: Path):
    """Second acquire on a live lock with on_lock='skip' returns False."""
    a = Lockfile(project="project", ticket_id=573, locks_dir=tmp_locks_dir)
    b = Lockfile(project="project", ticket_id=573, locks_dir=tmp_locks_dir)
    a.acquire(run_id="run-1", on_lock="fail")
    assert b.acquire(run_id="run-2", on_lock="skip") is False
    a.release()


def test_acquire_recovers_from_stale_lock(tmp_locks_dir: Path):
    """A lock whose PID is dead is treated as stale and replaced."""
    lock = Lockfile(project="project", ticket_id=573, locks_dir=tmp_locks_dir)
    # Manually write a lockfile with a definitely-dead PID
    lock.locks_dir.mkdir(parents=True, exist_ok=True)
    lock.path.write_text(
        '{"pid": 99999, "host": "dead-host", "created_at": "2020-01-01T00:00:00Z", "run_id": "old"}'
    )
    assert lock.is_stale()
    # Acquire should succeed despite the stale lock
    assert lock.acquire(run_id="new-run", on_lock="fail")


def test_acquire_aged_lock_is_stale(tmp_locks_dir: Path):
    """A lock older than STALE_LOCK_HOURS is stale even if PID is alive."""

    lock = Lockfile(project="project", ticket_id=573, locks_dir=tmp_locks_dir)
    lock.locks_dir.mkdir(parents=True, exist_ok=True)
    # Write a lock that's (STALE_LOCK_HOURS + 1) old, with OUR pid (so alive)
    old_time = (datetime.now(timezone.utc)
                - timedelta(hours=STALE_LOCK_HOURS + 1)).isoformat()
    lock.path.write_text(
        f'{{"pid": {os.getpid()}, "host": "test", "created_at": "{old_time}", "run_id": "old"}}'
    )
    assert lock.is_stale()
    # Acquire should succeed
    assert lock.acquire(run_id="new", on_lock="fail")


def test_live_lock_is_not_stale(tmp_locks_dir: Path):
    """A fresh lock with our own PID is not stale (we wouldn't acquire it from
    the same process; this test just verifies the staleness check is correct
    on a recent lock)."""
    lock = Lockfile(project="project", ticket_id=573, locks_dir=tmp_locks_dir)
    lock.locks_dir.mkdir(parents=True, exist_ok=True)
    lock.path.write_text(json.dumps({
        "pid": os.getpid(),
        "host": "test",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "run_id": "fresh",
    }))
    # If our pid is alive (it is, we're running this test),
    # the lock is fresh and not stale.
    assert not lock.is_stale()


def test_held_context_manager_releases(tmp_locks_dir: Path):
    """The held() context manager releases on exit."""
    lock = Lockfile(project="project", ticket_id=573, locks_dir=tmp_locks_dir)
    with lock.held(run_id="ctx-test", on_lock="fail"):
        assert lock.exists()
    assert not lock.exists()


def test_list_all_finds_locks(tmp_locks_dir: Path):
    """list_all parses filenames correctly."""
    Lockfile(project="project", ticket_id=573, locks_dir=tmp_locks_dir).acquire(
        run_id="r1", on_lock="fail",
    )
    Lockfile(project="project", ticket_id=574, locks_dir=tmp_locks_dir).acquire(
        run_id="r2", on_lock="fail",
    )
    Lockfile(project="project", ticket_id=999, locks_dir=tmp_locks_dir).acquire(
        run_id="r3", on_lock="fail",
    )
    locks = Lockfile.list_all(tmp_locks_dir)
    assert len(locks) == 3
    tickets = sorted(l.ticket_id for l in locks)
    assert tickets == [573, 574, 999]


def test_clean_stale_removes_only_stale(tmp_locks_dir: Path):
    """clean_stale removes stale locks but keeps fresh ones."""

    # Fresh lock
    fresh = Lockfile(project="project", ticket_id=573, locks_dir=tmp_locks_dir)
    fresh.acquire(run_id="r-fresh", on_lock="fail")
    # Stale lock (old)
    stale = Lockfile(project="project", ticket_id=574, locks_dir=tmp_locks_dir)
    stale.locks_dir.mkdir(parents=True, exist_ok=True)
    old_time = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
    stale.path.write_text(
        f'{{"pid": 99999, "host": "dead", "created_at": "{old_time}", "run_id": "old"}}'
    )
    removed = Lockfile.clean_stale(tmp_locks_dir)
    assert removed == 1
    assert fresh.exists()
    assert not stale.exists()


def test_steal_writes_lock_when_none_exists(tmp_locks_dir: Path):
    """steal() on an empty lock dir creates the lockfile with current PID."""
    lock = Lockfile(project="project", ticket_id=573, locks_dir=tmp_locks_dir)
    assert not lock.exists()
    lock.steal(run_id="run-steal-1")
    assert lock.exists()
    data = lock.read()
    assert data is not None
    assert data["pid"] == os.getpid()
    assert data["run_id"] == "run-steal-1"
    lock.release()


def test_steal_overwrites_stale_lock(tmp_locks_dir: Path):
    """steal() unconditionally overwrites an existing entry.

    We seed the lockfile with a fake dead PID, then steal it.
    """
    lock = Lockfile(project="project", ticket_id=573, locks_dir=tmp_locks_dir)
    lock.path.parent.mkdir(parents=True, exist_ok=True)
    # Write a stale lock with pid=1 (init — never alive on macOS, defunct PID).
    lock.path.write_text(json.dumps({
        "pid": 1,
        "host": "dead-host",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "run_id": "old-run",
    }))
    lock.steal(run_id="run-steal-2")
    data = lock.read()
    assert data["pid"] == os.getpid()
    assert data["run_id"] == "run-steal-2"
    lock.release()


def test_release_does_not_delete_another_runs_lock(tmp_path):
    """A caller whose acquire timed out (or never acquired) must not
    delete a live lock owned by another run. Seen in the wild: a
    lock-timeout run's finally-block released the lock a later run
    was legitimately holding (pilot lock-timeout on project#596)."""
    import json, os
    from gameplan.core.lockfile import Lockfile

    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()
    lock = Lockfile(project="x/y", ticket_id=1, locks_dir=locks_dir)
    # Another run holds the lock.
    lock.path.parent.mkdir(parents=True, exist_ok=True)
    lock.path.write_text(json.dumps({
        "pid": 999999, "host": "other-host",
        "created_at": "2026-01-01T00:00:00+00:00",
        "run_id": "someone-else",
    }))
    # We never acquired. release() must skip deletion.
    lock.release()
    assert lock.path.exists(), "release() deleted a lock owned by another run"


def test_release_deletes_own_lock(tmp_path):
    from gameplan.core.lockfile import Lockfile

    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()
    lock = Lockfile(project="x/y", ticket_id=2, locks_dir=locks_dir)
    assert lock.acquire(run_id="mine", on_lock="fail")
    lock.release()
    assert not lock.path.exists()


def test_second_acquire_same_process_times_out(tmp_path):
    """Same-process re-acquire is NOT silently idempotent (that
    would let two logical holders share a lock — see the fail/skip
    policy tests). The cmd_run flow avoids the second acquire
    entirely via runner.run(skip_lock=True). This test pins the
    contention semantics: a second acquire waits and times out."""
    import pytest
    from gameplan.core.lockfile import Lockfile

    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()
    cli_lock = Lockfile(project="x/y", ticket_id=3, locks_dir=locks_dir)
    assert cli_lock.acquire(run_id="cli-layer", on_lock="fail")

    runner_lock = Lockfile(project="x/y", ticket_id=3, locks_dir=locks_dir)
    with pytest.raises(TimeoutError):
        runner_lock.acquire(run_id="runner-layer", on_lock="wait",
                            poll_interval=0.05, max_wait=0.2)
    cli_lock.release()
    assert not cli_lock.path.exists()



def test_toctou_protection(tmp_path):
    """Concurrent threads must not delete each other's locks.

    Thread A reads a stale lock, decides to unlink it, but before
    it does, Thread B acquires the lock (O_EXCL). Thread A must not
    delete Thread B's live lock.
    """
    import threading
    import time
    from gameplan.core.lockfile import Lockfile

    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()
    lock_path = locks_dir / "proj--autofix-123.lock"

    # Seed with a stale lock (dead PID)
    lock_path.write_text(json.dumps({
        "pid": 999999,
        "host": "dead-host",
        "created_at": "2020-01-01T00:00:00Z",
        "run_id": "stale-run",
    }))

    acquired_by_thread_b = threading.Event()
    thread_b_lock_preserved = threading.Event()

    def thread_a():
        """Thread A tries to acquire (should find lock, see it's stale, delete it)."""
        lf = Lockfile(project="proj", ticket_id=123, locks_dir=locks_dir)
        lf.acquire(run_id="thread-a", on_lock="fail", max_wait=0.5)

    def thread_b():
        """Thread B acquires after Thread A reads but before it deletes."""
        # Give Thread A a moment to start checking is_stale
        time.sleep(0.005)
        lf = Lockfile(project="proj", ticket_id=123, locks_dir=locks_dir)
        acquired = lf.acquire(run_id="thread-b", on_lock="fail")
        if acquired:
            acquired_by_thread_b.set()
            # Wait a bit to let Thread A potentially run
            time.sleep(0.05)
            # Check if our lock is still there
            if lf.exists():
                thread_b_lock_preserved.set()
            lf.release()

    t_a = threading.Thread(target=thread_a)
    t_b = threading.Thread(target=thread_b)

    t_b.start()
    t_a.start()

    t_a.join()
    t_b.join()

    # Either Thread A got it first (stale lock was removed) and Thread B
    # waited, or Thread B got it after Thread A read but before it deleted.
    # In either case, a lock should still exist owned by someone.
    final_lock = Lockfile(project="proj", ticket_id=123, locks_dir=locks_dir)
    if final_lock.exists():
        # If a lock exists, it should be thread-b's if thread-b acquired
        data = final_lock.read()
        assert data["run_id"] in ("thread-a", "thread-b"), \
            "Lock should belong to thread-a or thread-b"
    # The key invariant: if thread_b acquired and the lock exists,
    # thread_a didn't delete it
    if acquired_by_thread_b.is_set():
        assert thread_b_lock_preserved.is_set(), \
            "TOCTOU: thread-a deleted thread-b's live lock"


def test_release_does_not_unlink_other_holders_lock(tmp_path):
    """release() must not unlink a lock held by a different process,
    even if our run_id matches (defense-in-depth).
    """
    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()
    lock = Lockfile(project="proj", ticket_id=42, locks_dir=locks_dir)

    # Simulate a lock held by the same PID but DIFFERENT run_id
    # (e.g., a previous run that crashed without releasing)
    lock.path.write_text(json.dumps({
        "pid": os.getpid(),  # Same PID
        "host": socket.gethostname(),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "run_id": "other-run-id",
    }))

    # We acquired nothing, so _acquired_run_id is None
    # release() should no-op without deleting
    lock.release()
    assert lock.path.exists(), \
        "release() deleted a lock owned by the same PID but different run_id"


def test_list_all_handles_project_names_with_autofix(tmp_path):
    """list_all() correctly parses project names containing '--autofix-'.

    A project named 'foo--autofix-bar' should be parsed as:
    project='foo', ticket_id=<id>  (not project='foo--autofix-bar')
    """
    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()

    # Create a lockfile with a project name containing '--autofix-'
    lock_path = locks_dir / "foo--autofix-bar--autofix-123.lock"
    lock_path.write_text(json.dumps({
        "pid": os.getpid(),
        "host": "test",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "run_id": "test-run",
    }))

    locks = Lockfile.list_all(locks_dir)
    assert len(locks) == 1, \
        f"Expected 1 lock, got {len(locks)}; project name with '--autofix-' was skipped"
    assert locks[0].project == "foo--autofix-bar", \
        f"Expected project='foo--autofix-bar', got '{locks[0].project}'"
    assert locks[0].ticket_id == 123
