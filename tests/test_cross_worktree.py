"""Cross-worktree concurrency test — issue #160.

The lockfile system is per-machine: ~/.gameplan/locks/<project>--autofix-<id>.lock
is shared across every gameplan process on the box, regardless of
which git worktree the CLI was launched from. This is the desired
behavior — running two `gameplan run` commands in parallel on the
same ticket MUST serialize, not corrupt state.

This test exercises:
  1. Two Lockfile instances (different ticket_ids) on the same
     project both acquire successfully — no false-positive contention.
  2. Two Lockfile instances on the SAME project + SAME ticket_id
     serialize: the second waits (or rejects, per on_lock policy).
  3. After release(), the next acquirer succeeds.
  4. Stale locks (>1h old, dead PID) are reclaimable.

#160: This is a "verify the contract holds" test, not a new
behavior. The lockfile system already does the right thing; this
test pins it down so future refactors can't silently regress.
"""
import os
import time
import uuid
from pathlib import Path

import pytest

from gameplan.core.lockfile import Lockfile, DEFAULT_LOCKS_DIR


@pytest.fixture
def locks_dir(tmp_path, monkeypatch):
    """Use a per-test locks dir so we don't trample the operator's
    real ~/.gameplan/locks."""
    d = tmp_path / "locks"
    d.mkdir()
    return d


def _make_lockfile(locks_dir: Path, project: str, ticket_id: int) -> Lockfile:
    return Lockfile(project=project, ticket_id=ticket_id, locks_dir=locks_dir)


def test_different_tickets_on_same_project_do_not_conflict(locks_dir):
    """Two runs targeting DIFFERENT tickets of the same project
    should both acquire cleanly — locks are per-ticket."""
    a = _make_lockfile(locks_dir, "o/r", 1)
    b = _make_lockfile(locks_dir, "o/r", 2)
    assert a.acquire(run_id="aaaaaaaa") is True
    try:
        assert b.acquire(run_id="bbbbbbbb") is True
    finally:
        a.release()
        b.release()


def test_same_project_same_ticket_second_waits_or_rejects(locks_dir):
    """The canonical cross-worktree case: two operators (or two
    worktrees) targeting the same ticket must not both proceed.
    The default on_lock='wait' policy means the second acquire
    blocks until the first releases; on_lock='skip' returns False."""
    a = _make_lockfile(locks_dir, "o/r", 42)
    b = _make_lockfile(locks_dir, "o/r", 42)

    # Acquire A from "this worktree".
    assert a.acquire(run_id="aaaaaaaa") is True
    try:
        # Acquiring B with on_lock='skip' should return False
        # without modifying state.
        result = b.acquire(run_id="bbbbbbbb", on_lock="skip")
        assert result is False, (
            "second acquire on same ticket must NOT proceed when "
            "on_lock='skip'"
        )
    finally:
        a.release()

    # After release, B can acquire.
    assert b.acquire(run_id="bbbbbbbb") is True
    b.release()


def test_two_worktrees_same_lockfile_dir_serialize(locks_dir):
    """#160: the cross-worktree case — both Lockfile instances
    point at the same on-disk locks_dir. Acquire-release sequence
    must work atomically across the two "processes"."""
    # Simulate worktree A.
    a = _make_lockfile(locks_dir, "nathan1313/gameplan", 160)
    # Simulate worktree B — same project, same ticket, same dir.
    b = _make_lockfile(locks_dir, "nathan1313/gameplan", 160)

    # Sequence: A acquires, B waits briefly, A releases, B acquires.
    assert a.acquire(run_id="aaaa") is True
    # B should NOT acquire while A holds (with default wait policy,
    # this blocks indefinitely in the real runner; here we test
    # the explicit skip path to avoid blocking pytest).
    assert b.acquire(run_id="bbbb", on_lock="skip") is False
    a.release()
    assert b.acquire(run_id="bbbb") is True
    b.release()


def test_release_allows_next_acquirer(locks_dir):
    """After release(), the next acquirer gets the lock immediately."""
    lock = _make_lockfile(locks_dir, "o/r", 7)
    assert lock.acquire(run_id="first") is True
    lock.release()
    # Re-acquire with a different run_id.
    assert lock.acquire(run_id="second") is True
    lock.release()


def test_stale_lock_is_reclaimable(locks_dir, monkeypatch):
    """A lock whose writer died (PID not running + ts older than the
    staleness threshold) should be stealable by a new acquirer."""
    lock = _make_lockfile(locks_dir, "o/r", 9)
    # Acquire then manually rewrite the lock JSON with a dead PID
    # and a timestamp far in the past.
    assert lock.acquire(run_id="dead") is True
    lock_path = lock.path
    import json
    payload = json.loads(lock_path.read_text())
    # PID 99999999 is almost certainly not running. ts is 2h ago,
    # which exceeds the default staleness threshold.
    payload["pid"] = 99999999
    payload["ts"] = time.time() - 7200
    lock_path.write_text(json.dumps(payload))
    lock.release()  # clean up the in-memory state; file is already stale.

    # A new acquirer should be able to steal the stale lock.
    lock2 = _make_lockfile(locks_dir, "o/r", 9)
    assert lock2.acquire(run_id="reviver") is True
    lock2.release()


def test_lockfile_path_is_stable_across_instances(locks_dir):
    """Two Lockfile instances on the same (project, ticket_id) MUST
    resolve to the same path. Otherwise concurrent acquisition could
    pick non-conflicting files."""
    a = _make_lockfile(locks_dir, "o/r", 100)
    b = _make_lockfile(locks_dir, "o/r", 100)
    assert a.path == b.path
