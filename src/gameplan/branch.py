"""Branch helper — git branch operations used by gameplan steps.

All branch-level git operations go through this module:
- rebase_branch_on_main (ff-only with destructive fallback)
- is_empty_diff (for PR-diff guards)
- get_branch_diff (raw diff text)

Why: legacy code inlined 100+ lines of git logic inside
do_attempt_fix and do_create_pr. Each step now just calls
the helper. Subprocess invocations are isolated here.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Optional


def run_git(*args: str, cwd: Path, check: bool = False) -> subprocess.CompletedProcess:
    """Run a git command. Returns CompletedProcess with stdout/stderr."""
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True, text=True,
        check=check,
    )


def fetch_main(cwd: Path) -> bool:
    """`git fetch origin main`. Returns True on success."""
    result = run_git("fetch", "origin", "main", cwd=cwd)
    return result.returncode == 0


def origin_main_exists(cwd: Path) -> bool:
    """Check if origin/main ref exists."""
    result = run_git(
        "rev-parse", "--verify", "origin/main", cwd=cwd,
    )
    return result.returncode == 0


def divergence_shape(cwd: Path) -> str:
    """Return divergence shape of HEAD vs origin/main:
    - "behind": main is strictly ahead (fast-forward safe)
    - "ahead": branch is strictly ahead (no-op rebase)
    - "diverged": both have diverged (rebase conflict risk)
    - "unknown": no origin/main, no remote, etc.
    """
    if not origin_main_exists(cwd):
        return "unknown"
    main_ahead = run_git(
        "merge-base", "--is-ancestor", "HEAD", "origin/main", cwd=cwd,
    )
    head_ahead = run_git(
        "merge-base", "--is-ancestor", "origin/main", "HEAD", cwd=cwd,
    )
    # main_ahead=0 means origin/main is descendant of HEAD (HEAD ahead)
    # head_ahead=0 means HEAD is descendant of origin/main (main ahead)
    if main_ahead.returncode == 0 and head_ahead.returncode != 0:
        return "ahead"
    if head_ahead.returncode == 0 and main_ahead.returncode != 0:
        return "behind"
    if main_ahead.returncode != 0 and head_ahead.returncode != 0:
        return "diverged"
    return "equal"


def rebase_branch_on_main(cwd: Path, branch: str) -> str:
    """Fast-forward merge origin/main into the working branch.

    Three outcomes:
    - "ff": behind → ff-only merge succeeded
    - "noop": ahead → nothing to rebase
    - "rebased": diverged → rebase succeeded
    - "discarded": diverged → rebase conflict, branch reset (destructive)
    - "error": uncaught

    Caller should always fall through to "noop" rather than block on
    rebase failure — the coder can still work on a stale branch.
    """
    if not fetch_main(cwd):
        return "noop"  # No remote; nothing to rebase onto
    if not origin_main_exists(cwd):
        return "noop"

    shape = divergence_shape(cwd)
    if shape == "behind":
        ff = run_git("merge", "--ff-only", "origin/main", cwd=cwd)
        return "ff" if ff.returncode == 0 else "error"
    if shape == "ahead":
        return "noop"
    if shape == "equal":
        return "noop"
    if shape == "diverged":
        rb = run_git("rebase", "origin/main", cwd=cwd)
        if rb.returncode == 0:
            return "rebased"
        # Conflict: abort, drop work, recreate at origin/main
        run_git("rebase", "--abort", cwd=cwd)
        run_git("reset", "--hard", "origin/main", cwd=cwd)
        return "discarded"
    return "noop"


def is_empty_diff(cwd: Path, branch: str) -> bool:
    """Return True if the branch has no commits ahead of origin/main."""
    diff = run_git(
        "diff", f"origin/main...{branch}", cwd=cwd,
    )
    return not diff.stdout.strip()


def get_branch_diff(cwd: Path, branch: str) -> str:
    """Return the unified diff for branch vs origin/main."""
    diff = run_git("diff", f"origin/main...{branch}", cwd=cwd)
    return diff.stdout


def has_unmerged_commits(cwd: Path, branch: str) -> bool:
    """Return True if branch has any commits ahead of origin/main."""
    rev = run_git("rev-list", "--count", f"origin/main..{branch}", cwd=cwd)
    if rev.returncode != 0:
        return False
    try:
        return int(rev.stdout.strip()) > 0
    except ValueError:
        return False