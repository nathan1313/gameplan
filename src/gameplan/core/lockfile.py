"""Lockfile — per-issue concurrency control for gameplan runs.

Each gameplan run holds an exclusive lock on the (project, ticket)
pair it's working on, so two concurrent runs don't fight over the
same branch / PR / coders.

Lock file format:
  <project>--autofix-<ticket>.lock
Stored at ~/.gameplan/locks/ (configurable).

Lock file content is JSON:
  {
    "pid": 12345,
    "host": "dev-workstation",
    "created_at": "2026-09-02T14:30:00Z",
    "run_id": "a3b9c1e0"
  }

Stale lock detection: `kill -0 <pid>` checks liveness. A lock is
stale if the holder PID is dead OR older than 24 hours (whichever
comes first).
"""

from __future__ import annotations

import errno
import json
import logging
import os
import re
import socket
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, Optional

log = logging.getLogger("gameplan.lockfile")

# Regex to parse lock filenames while allowing project names to contain "--autofix-".
# Matches: <project>--autofix-<ticket_id>.lock
# The project portion stops at the LAST occurrence of "--autofix-".
_LOCKFILE_RE = re.compile(
    r"^(?P<project>.+?)--autofix-(?P<ticket>\d+)\.lock$"
)

DEFAULT_LOCKS_DIR = Path("~/.gameplan/locks").expanduser()
STALE_LOCK_HOURS = 24


@dataclass
class Lockfile:
    """Per-(project, ticket) lock. Acquire blocks or fails per on_lock."""

    project: str
    ticket_id: int
    locks_dir: Path = DEFAULT_LOCKS_DIR
    # Set by acquire()/steal() on success; release() uses it to avoid
    # deleting a lock owned by a different run.
    _acquired_run_id: Optional[str] = field(default=None, repr=False)

    @property
    def path(self) -> Path:
        return self.locks_dir / f"{self.project}--autofix-{self.ticket_id}.lock"

    def exists(self) -> bool:
        return self.path.exists()

    def read(self) -> Optional[dict]:
        """Read the lockfile contents. Returns None if missing."""
        if not self.path.exists():
            return None
        try:
            return json.loads(self.path.read_text())
        except json.JSONDecodeError:
            return None

    def is_pid_alive(self, pid: int) -> bool:
        """Check if pid is alive. Returns False on permission errors
        (process owned by another user) or non-existent pid.
        """
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            # Different user owns the process — still alive
            return True
        except OSError:
            return False

    def is_stale(self) -> bool:
        """A lock is stale if the holder PID is dead OR the lock
        is older than STALE_LOCK_HOURS.
        """
        data = self.read()
        if data is None:
            return True  # unreadable == stale
        pid = data.get("pid")
        if pid and not self.is_pid_alive(pid):
            return True
        created_str = data.get("created_at")
        if created_str:
            try:
                created = datetime.fromisoformat(created_str)
                if datetime.now(timezone.utc) - created > timedelta(hours=STALE_LOCK_HOURS):
                    return True
            except ValueError:
                pass
        return False

    def _is_truly_stale(self) -> bool:
        """Re-read after a brief wait to handle TOCTOU races.

        After we decide a lock is stale and before we unlink it, a
        concurrent process may have acquired the lock (via O_EXCL).
        We re-check after a small delay; if the state changed, we
        abort (return False) so the caller treats the lock as live.
        """
        is_stale_now = self.is_stale()
        for _ in range(3):
            time.sleep(0.01)
            if self.is_stale() != is_stale_now:
                # State changed during our check; abort
                return False
        return is_stale_now

    def acquire(
        self,
        run_id: str,
        on_lock: str = "wait",
        poll_interval: float = 5.0,
        max_wait: float = 1800.0,
    ) -> bool:
        """Acquire the lock. Blocks, fails, or skips per on_lock.

        on_lock:
          - "wait": poll until lock released or stale (max_wait timeout)
          - "fail": raise immediately if held by live holder
          - "skip": return False (caller proceeds without lock)

        Returns True if acquired, False if on_lock=skip and skipped.
        Raises LockfileHeld if on_lock=fail.
        """
        deadline = time.monotonic() + max_wait
        # Ensure BOTH self.locks_dir AND the project subdirectory exist.
        # self.path = self.locks_dir / f"{self.project}--autofix-..." so its
        # parent is locks_dir/<project>, which won't be created by locks_dir
        # alone. Without this, os.open(O_CREAT) raises FileNotFoundError when
        # the project subdirectory doesn't yet exist.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        while True:
            now = time.monotonic()
            if not self.path.exists():
                # Try to acquire
                try:
                    fd = os.open(
                        self.path,
                        os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                        0o600,
                    )
                    payload = json.dumps({
                        "pid": os.getpid(),
                        "host": socket.gethostname(),
                        "created_at": datetime.now(timezone.utc).isoformat(),
                        "run_id": run_id,
                    })
                    os.write(fd, payload.encode())
                    os.close(fd)
                    self._acquired_run_id = run_id
                    return True
                except OSError as e:
                    if e.errno != errno.EEXIST:
                        raise
            # File exists: check if stale (with TOCTOU protection)
            if self._is_truly_stale():
                self.path.unlink(missing_ok=True)
                continue
            # Live holder — apply on_lock policy
            if on_lock == "fail":
                data = self.read() or {}
                raise LockfileHeld(
                    f"lock held by PID {data.get('pid')} on host "
                    f"{data.get('host', '?')} (run_id={data.get('run_id', '?')}) "
                    f"at {self.path}"
                )
            if on_lock == "skip":
                return False
            # wait
            if now > deadline:
                raise TimeoutError(
                    f"timed out waiting for lock at {self.path}"
                )
            time.sleep(poll_interval)

    def release(self) -> None:
        """Release the lock. Silently ignores missing files (already
        released).

        Only deletes when we can confirm ownership: both the pid and
        run_id must match what we acquired with (or we never acquired
        and the file is gone). A caller whose acquire() TIMED OUT or
        FAILED never held the lock — unlinking then would delete
        another run's live lock (seen in the wild: a lock-timeout run's
        finally-block released the lock a subsequent run was
        legitimately holding).
        """
        if self._acquired_run_id is None:
            # We never acquired; safe to no-op
            return
        try:
            content = self.path.read_text()
        except FileNotFoundError:
            return
        data = json.loads(content)
        owner_pid = data.get("pid")
        owner_run = data.get("run_id")
        # Don't unlink if pid XOR run_id mismatch (could be a different holder)
        if owner_pid != os.getpid() or owner_run != self._acquired_run_id:
            log.warning(
                "release: lock %s held by pid=%s, run_id=%s; "
                "we are pid=%s, run_id=%s; not unlinking",
                self.path, owner_pid, owner_run,
                os.getpid(), self._acquired_run_id,
            )
            return
        self.path.unlink(missing_ok=True)

    def steal(self, run_id: str) -> None:
        """Unconditionally overwrite the lockfile with the current PID.

        Unlike acquire(), this does NOT consult is_stale() — by
        explicit operator request, we replace any existing entry
        (live or stale) with our PID + ISO timestamp. The prior PID,
        if readable, is logged at INFO level so the takeover is at
        least auditable in the per-step log.

        Use only when the operator has confirmed the prior holder is
        abandoned. For policy-driven decisions, see acquire(on_lock=...).
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        prior_pid = None
        if self.path.exists():
            data = self.read() or {}
            prior_pid = data.get("pid")
        # O_CREAT | O_TRUNC overwrites any existing file atomically.
        fd = os.open(
            self.path,
            os.O_CREAT | os.O_TRUNC | os.O_WRONLY,
            0o600,
        )
        try:
            payload = json.dumps({
                "pid": os.getpid(),
                "host": socket.gethostname(),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "run_id": run_id,
            })
            os.write(fd, payload.encode())
        finally:
            os.close(fd)
        self._acquired_run_id = run_id
        if prior_pid and prior_pid != os.getpid():
            # Local import to avoid pulling logging into the top-level
            # import path; the lockfile module is imported very early.
            import logging
            logging.getLogger(__name__).info(
                "stole lock at %s (prior pid=%s, new pid=%s, run_id=%s)",
                self.path, prior_pid, os.getpid(), run_id,
            )

    @contextmanager
    def held(
        self,
        run_id: str,
        on_lock: str = "wait",
        poll_interval: float = 5.0,
        max_wait: float = 1800.0,
    ) -> Iterator[None]:
        """Context manager: acquire on entry, release on exit."""
        acquired = self.acquire(
            run_id=run_id, on_lock=on_lock,
            poll_interval=poll_interval, max_wait=max_wait,
        )
        if not acquired:
            # on_lock == "skip"
            yield
            return
        try:
            yield
        finally:
            self.release()

    # ----- class-level helpers -----

    @classmethod
    def list_all(cls, locks_dir: Path = DEFAULT_LOCKS_DIR) -> list["Lockfile"]:
        """List all current lockfiles in locks_dir."""
        if not locks_dir.exists():
            return []
        result = []
        for path in sorted(locks_dir.glob("*.lock")):
            # parse filename "project--autofix-N.lock" using regex
            # that allows project names to contain "--autofix-"
            m = _LOCKFILE_RE.match(path.name)
            if not m:
                continue
            project = m.group("project")
            try:
                ticket_id = int(m.group("ticket"))
            except ValueError:
                continue
            result.append(cls(project=project, ticket_id=ticket_id, locks_dir=locks_dir))
        return result

    @classmethod
    def clean_stale(cls, locks_dir: Path = DEFAULT_LOCKS_DIR) -> int:
        """Remove all stale locks. Returns count removed."""
        removed = 0
        for lock in cls.list_all(locks_dir):
            if lock.is_stale():
                lock.path.unlink(missing_ok=True)
                removed += 1
        return removed


class LockfileHeld(Exception):
    """Raised by acquire(on_lock="fail") when a live holder exists."""
    pass
