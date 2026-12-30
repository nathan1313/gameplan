"""DoApplyDiffStep — re-use a prior run's diff on a fresh worktree.

Until now do_recall_prior_runs returned summaries from prior runs
but no way to re-use the actual diff. Common patterns that need this:

- Cross-repo fix porting: a bug landed on example/project and needs
  to be applied to example/project-fork.
- Backports: a fix on main needs to land on release/2.4.
- Cherry-picking: re-run a do_attempt_fix from a stale branch.
- Test reproduction: take the diff from a bug, apply it to a
  fresh repo, run do_run_tests to confirm it's a bug.

Today every one of these requires the operator to manually
git diff a worktree under ~/.gameplan/worktrees/, copy it into
the new repo, and orchestrate the steps themselves.

State keys read:
    state.extract_diff_source_run_id     str (for extract mode)
    state.extract_diff_base              str (default "main")
    state.apply_diff                     str (the diff body)
    state.apply_diff_strategy            "apply" | "apply-3way" (default "apply")
    state.apply_diff_target_dir          str (default: current worktree)

State keys written (via StepResult.data):
    extract:   diff (str), diff_files (list[str])
    apply:     applied (bool), applied_files (list[str])

Outcomes:
    success         diff extracted / applied cleanly
    failure         extract failed, apply rejected (with stderr in data)
    needs_human     3-way merge couldn't auto-resolve
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Optional

from gameplan.step import Step, StepResult, step


_WORKTREES_BASE = Path(os.environ.get("GAMEPLAN_WORKTREES", str(Path.home() / ".gameplan" / "worktrees")))

# Run IDs in our DB are ULIDs (26 chars) or UUIDs. Be strict.
_RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _validate_run_id(run_id: str) -> str:
    """Validate and return run_id, raising ValueError if malformed."""
    if not isinstance(run_id, str) or not _RUN_ID_PATTERN.match(run_id):
        raise ValueError(f"run_id must match {_RUN_ID_PATTERN.pattern}: {run_id!r}")
    return run_id


def _run_git(args: list[str], cwd: Path) -> tuple[int, str, str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _worktree_for_run(run_id: str) -> Optional[Path]:
    """Locate the worktree for a prior run by convention.

    Convention: ~/.gameplan/worktrees/<run_id>/. If the directory
    exists and is a git worktree, return its path. Otherwise None.
    """
    safe_run_id = _validate_run_id(run_id)  # raises before any Path op
    p = _WORKTREES_BASE / safe_run_id
    # Defense-in-depth: confirm resolved path is still under _WORKTREES_BASE
    try:
        p.resolve().relative_to(_WORKTREES_BASE.resolve())
    except ValueError:
        return None
    if not p.exists():
        return None
    rc, out, err = _run_git(["rev-parse", "--is-inside-work-tree"], p)
    if rc != 0:
        return None
    return p


def _extract_diff(source_run_id: str, base: str) -> StepResult:
    """Extract the diff from a prior run's worktree."""
    worktree = _worktree_for_run(source_run_id)
    if worktree is None:
        return StepResult.failure(
            error=f"worktree not found for run_id={source_run_id} (expected at {_WORKTREES_BASE / source_run_id})",
            source_run_id=source_run_id,
        )

    rc, out, err = _run_git(["diff", f"{base}..HEAD"], worktree)
    if rc != 0:
        return StepResult.failure(
            error=f"git diff failed: {err.strip() or out.strip()}",
            source_run_id=source_run_id,
            worktree=str(worktree),
        )

    diff = out
    file_list = [f for f in diff.splitlines() if f.startswith("diff --git a/")]
    files = []
    for line in file_list:
        m = re.match(r"diff --git a/(\S+) b/", line)
        if m:
            files.append(m.group(1))

    return StepResult.success(
        diff=diff,
        diff_files=files,
        source_run_id=source_run_id,
        worktree=str(worktree),
        base=base,
    )


def _apply_diff(diff: str, target_dir: str, strategy: str) -> StepResult:
    """Apply a diff to the current worktree (or target dir)."""
    target = Path(target_dir or os.getcwd())
    if not target.exists():
        return StepResult.failure(
            error=f"target dir does not exist: {target}",
            target_dir=str(target),
        )

    if not diff or not diff.strip():
        return StepResult.failure(
            error="apply_diff is empty",
            target_dir=str(target),
        )

    cmd = ["apply"]
    if strategy == "apply-3way":
        cmd.append("--3way")
    elif strategy != "apply":
        return StepResult.failure(
            error=f"unknown apply strategy {strategy!r} (expected 'apply' or 'apply-3way')",
            target_dir=str(target),
        )

    # Pipe the diff via stdin so we don't need to write a temp file
    proc = subprocess.run(
        ["git", *cmd],
        cwd=target,
        input=diff,
        capture_output=True,
        text=True,
    )

    if proc.returncode != 0:
        stderr = proc.stderr.strip()
        # 3-way that still failed → escalate to human
        is_conflict = (
            "conflict" in stderr.lower()
            or "does not match index" in stderr.lower()
        )
        if strategy == "apply-3way" and is_conflict:
            return StepResult(
                outcome="needs_human",
                data={
                    "error": f"3-way merge couldn't resolve conflicts: {stderr}",
                    "target_dir": str(target),
                    "strategy": strategy,
                },
            )
        return StepResult.failure(
            error=f"git apply failed: {stderr or proc.stdout.strip()}",
            target_dir=str(target),
            strategy=strategy,
        )

    # Get the list of files actually modified
    rc, status_out, _ = _run_git(["status", "--porcelain"], target)
    applied_files = []
    if rc == 0:
        for line in status_out.splitlines():
            # Format: "XY filename" — extract just the filename
            parts = line.split(maxsplit=1)
            if len(parts) == 2:
                applied_files.append(parts[1])

    return StepResult.success(
        applied=True,
        applied_files=applied_files,
        target_dir=str(target),
        strategy=strategy,
    )


def _validate_state(state: dict) -> StepResult | None:
    """Either extract or apply mode. Determine which."""
    has_extract = state.get("extract_diff_source_run_id")
    has_apply = state.get("apply_diff")
    if not has_extract and not has_apply:
        return StepResult.failure(
            error="either extract_diff_source_run_id or apply_diff is required"
        )
    if has_extract and has_apply:
        return StepResult.failure(
            error="set extract_diff_source_run_id OR apply_diff, not both"
        )

    base = state.get("extract_diff_base")
    if base is not None and not isinstance(base, str):
        return StepResult.failure(
            error=f"extract_diff_base must be str, got {type(base).__name__}"
        )

    strategy = state.get("apply_diff_strategy", "apply")
    if strategy not in ("apply", "apply-3way"):
        return StepResult.failure(
            error=f"apply_diff_strategy must be 'apply' or 'apply-3way', got {strategy!r}"
        )

    target = state.get("apply_diff_target_dir")
    if target is not None and not isinstance(target, str):
        return StepResult.failure(
            error=f"apply_diff_target_dir must be str, got {type(target).__name__}"
        )

    apply_diff = state.get("apply_diff")
    if apply_diff is not None and not isinstance(apply_diff, str):
        return StepResult.failure(
            error=f"apply_diff must be str, got {type(apply_diff).__name__}"
        )

    return None


@step
class DoExtractDiffStep(Step):
    name = "do_extract_diff"

    def run(self, state: dict, profiles: list) -> StepResult:
        bad = _validate_state(state)
        if bad is not None:
            return bad

        source_run_id = state.get("extract_diff_source_run_id")
        if not source_run_id:
            return StepResult.failure(error="extract_diff_source_run_id is required for do_extract_diff")

        base = state.get("extract_diff_base") or "main"
        return _extract_diff(source_run_id, base)


@step
class DoApplyDiffStep(Step):
    name = "do_apply_diff"

    def run(self, state: dict, profiles: list) -> StepResult:
        bad = _validate_state(state)
        if bad is not None:
            return bad

        diff = state.get("apply_diff")
        if not diff:
            return StepResult.failure(error="apply_diff is required for do_apply_diff")

        target_dir = state.get("apply_diff_target_dir") or ""
        strategy = state.get("apply_diff_strategy", "apply")
        return _apply_diff(diff, target_dir, strategy)
