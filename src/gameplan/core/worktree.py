"""Worktree — git worktree wrapper for per-run isolation.

Each gameplan run gets its own worktree at
~/.gameplan/worktrees/<run-id>/ to avoid branch-checkout conflicts
between concurrent runs on the same repo.

Worktree semantics:
- create(): `git worktree add -b <branch> <path> <base>` where the
  branch name is `<prefix>-<ticket>-<run-id>` (run-id suffix
  prevents collisions when two runs target the same ticket). The
  prefix defaults to `gameplan/autofix` (the pre-generic name was
  the old pipeline's initials); GAMEPLAN_BRANCH_PREFIX overrides.
- remove(): `git worktree remove --force <path>` plus prune of any
  stale refs.
- keep_worktree=True (passed from CLI): skip remove() on context exit.

The runner creates the worktree AFTER acquiring the lockfile so
two runs on the same ticket can never both create worktrees.
"""

from __future__ import annotations

import logging
import os
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional


DEFAULT_WORKTREES_DIR = Path("~/.gameplan/worktrees").expanduser()
log = logging.getLogger("gameplan.worktree")

# Branch prefix for run branches. Neutral default; the old
# pipeline's `iacp/` prefix is available via the env override for
# operators with automation watching those branch names.
DEFAULT_BRANCH_PREFIX = "gameplan/autofix"


@dataclass
class Worktree:
    """A git worktree at path, rooted at a specific project repo."""

    path: Path
    project_dir: Path
    ticket_id: int
    run_id: str

    @property
    def branch(self) -> str:
        """Branch name: <prefix>-<ticket>-<run-id>.

        Prefix: GAMEPLAN_BRANCH_PREFIX env, else the neutral
        `gameplan/autofix` default."""
        prefix = os.environ.get("GAMEPLAN_BRANCH_PREFIX", DEFAULT_BRANCH_PREFIX)
        return f"{prefix}-{self.ticket_id}-{self.run_id[:6]}"

    def create(self, base: str = "origin/main") -> None:
        """Create the worktree with a fresh branch from base.

        Creates <path>/ as a git worktree. The branch is
        <prefix>-<ticket>-<run-id-prefix> (see the branch property).
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            raise FileExistsError(f"worktree already exists: {self.path}")
        result = subprocess.run(
            ["git", "-C", str(self.project_dir), "worktree", "add",
             "-b", self.branch, str(self.path), base],
            capture_output=True, text=True, check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"git worktree add failed: rc={result.returncode} "
                f"stderr={result.stderr[:500]}"
            )
        log.info("created worktree %s on branch %s", self.path, self.branch)

    def remove(self, force: bool = False) -> None:
        """Remove the worktree. Idempotent on missing worktree."""
        if not self.path.exists():
            return
        cmd = [
            "git", "-C", str(self.project_dir), "worktree", "remove",
        ]
        if force:
            cmd.append("--force")
        cmd.append(str(self.path))
        result = subprocess.run(
            cmd, capture_output=True, text=True, check=False,
        )
        if result.returncode != 0:
            log.warning(
                "git worktree remove failed for %s: rc=%d stderr=%s",
                self.path, result.returncode, result.stderr[:200],
            )
            return
        log.info("removed worktree %s", self.path)
        # Prune the now-detached branch so subsequent runs don't
        # accumulate stale refs.
        subprocess.run(
            ["git", "-C", str(self.project_dir), "branch", "-D", self.branch],
            capture_output=True, text=True, check=False,
        )

    def exists(self) -> bool:
        """Worktree exists if its path is on disk AND is a registered
        git worktree in the parent repo.
        """
        if not self.path.exists():
            return False
        result = subprocess.run(
            ["git", "-C", str(self.project_dir), "worktree", "list",
             "--porcelain"],
            capture_output=True, text=True, check=False,
        )
        return str(self.path) in result.stdout

    @classmethod
    def list_active(cls, project_dir: Path) -> list[Path]:
        """List registered worktrees for a project repo.

        Parses `git worktree list --porcelain` output. Porcelain format is
        line-oriented with entries like:
            worktree /path/to/worktree
            HEAD abc123...
            branch refs/heads/main
            detached            # only when HEAD is detached
            locked [reason]     # only when the worktree is locked
        We only return paths from lines starting with "worktree "; every
        other record keyword (HEAD, branch, detached, locked, prunable,
        bare) is metadata and must never leak into the result as a literal
        Path token. Empty stdout (no registered worktrees) returns [].
        A nonzero git exit propagates as subprocess.CalledProcessError
        (check=True), consistent with the rest of the module's strict
        read-only queries.
        """
        result = subprocess.run(
            ["git", "-C", str(project_dir), "worktree", "list", "--porcelain"],
            capture_output=True, text=True, check=True,
        )
        worktrees: list[Path] = []
        for line in result.stdout.splitlines():
            if line.startswith("worktree "):
                worktrees.append(Path(line.split(maxsplit=1)[1]))
        return worktrees

    @contextmanager
    def held(self, base: str = "origin/main", keep: bool = False) -> Iterator[Path]:
        """Context manager: create on entry, remove on exit (unless
        keep=True).
        """
        self.create(base=base)
        try:
            yield self.path
        finally:
            if not keep:
                self.remove()
