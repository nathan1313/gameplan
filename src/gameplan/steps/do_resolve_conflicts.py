"""DoResolveConflictsStep — automated merge-conflict resolution.

Triggered by a merge --conflicting--> edge. The PR branch sits in
the run's worktree; the step merges origin/main into it, hands the
conflict to the resolver profile (a coder with tool access — it
edits the conflicted files and commits itself), then pushes the
updated branch. A follow-up do_merge_pr step id (merge-retry) then
re-views the PR and merges.

Conservative exits: no worktree, no profile, merge command itself
failing for non-conflict reasons, or a resolver that reports
failure — all needs-human. Conflicts a model shouldn't touch
(mass renames, generated files) are the resolver profile's prompt
problem, not this step's.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from gameplan.step import Step, step
from gameplan.steps._helpers.results import ResolveConflictsResult


@step
class DoResolveConflictsStep(Step):
    name = "do_resolve_conflicts"

    def run(self, state: dict[str, Any], profiles: list[Any]) -> ResolveConflictsResult:
        worktree = state.get("worktree_path")
        if not worktree:
            return ResolveConflictsResult(
                outcome="needs-human", summary="no worktree in state",
            )
        if not profiles:
            return ResolveConflictsResult(
                outcome="needs-human", summary="no resolver profile configured",
            )
        cwd = Path(str(worktree))

        merge = subprocess.run(
            ["git", "merge", "origin/main"],
            cwd=cwd, capture_output=True, text=True, timeout=120,
        )
        if merge.returncode == 0:
            # No conflicts after all (GitHub's mergeable flag was
            # stale, or main moved on). Push and let merge-retry run.
            if self._push(cwd, state):
                return ResolveConflictsResult(
                    outcome="resolved",
                    summary="merged origin/main cleanly (no conflicts)",
                )
            return ResolveConflictsResult(
                outcome="needs-human", summary="push after clean merge failed",
            )

        conflicted = subprocess.run(
            ["git", "diff", "--name-only", "--diff-filter=U"],
            cwd=cwd, capture_output=True, text=True, timeout=30,
        )
        files = conflicted.stdout.strip()
        if not files:
            # Merge failed for a non-conflict reason (diverged
            # history, permissions). Abort the merge and bail.
            subprocess.run(
                ["git", "merge", "--abort"],
                cwd=cwd, capture_output=True, timeout=30,
            )
            return ResolveConflictsResult(
                outcome="needs-human",
                summary=f"git merge failed without conflicts: {merge.stderr.strip()[:200]}",
            )

        profile = profiles[0]
        from gameplan.hermes import run_hermes_chat

        prompt = (
            "Resolve the merge conflicts in this worktree. `git merge "
            "origin/main` is in progress and these files are conflicted:\n\n"
            f"{files}\n\n"
            f"The branch is the fix for issue #{state.get('ticket_id', '?')}: "
            f"{state.get('title', '')}\n\n"
            "Rules:\n"
            "- Preserve BOTH intents: the branch's fix AND whatever main "
            "changed. When they truly collide, the branch's fix wins for "
            "behavior, main wins for structure.\n"
            "- Minimal edits — do not refactor around the conflict.\n"
            "- Edit each conflicted file, `git add` it, then "
            "`git commit --no-edit` to complete the merge.\n"
            "- End with OUTCOME: fixed and a summary of each resolution."
        )
        result = run_hermes_chat(
            profile=profile,
            user_prompt=prompt,
            cwd=cwd,
            timeout=int(state.get("step_timeout", 900)),
        )
        if result.outcome not in ("fixed", "already-fixed", "success"):
            subprocess.run(
                ["git", "merge", "--abort"],
                cwd=cwd, capture_output=True, timeout=30,
            )
            return ResolveConflictsResult(
                outcome="needs-human",
                summary=f"resolver failed: {result.summary[:200]}",
                cost_usd=result.cost_usd,
                profile_name=getattr(profile, "name", ""),
            )

        # Verify the merge actually completed before pushing.
        status = subprocess.run(
            ["git", "diff", "--name-only", "--diff-filter=U"],
            cwd=cwd, capture_output=True, text=True, timeout=30,
        )
        if status.stdout.strip():
            subprocess.run(
                ["git", "merge", "--abort"],
                cwd=cwd, capture_output=True, timeout=30,
            )
            return ResolveConflictsResult(
                outcome="needs-human",
                summary="resolver reported success but conflicts remain",
                cost_usd=result.cost_usd,
                profile_name=getattr(profile, "name", ""),
            )
        if not self._push(cwd, state):
            return ResolveConflictsResult(
                outcome="needs-human",
                summary="push after resolution failed",
                cost_usd=result.cost_usd,
                profile_name=getattr(profile, "name", ""),
            )
        names = files.splitlines()
        shown = ", ".join(names[:5]) + ("…" if len(names) > 5 else "")
        return ResolveConflictsResult(
            outcome="resolved",
            summary=f"conflicts resolved in {len(names)} file(s): {shown}",
            cost_usd=result.cost_usd,
            profile_name=getattr(profile, "name", ""),
        )

    def _push(self, cwd: Path, state: dict[str, Any]) -> bool:
        branch = state.get("expected_branch") or state.get("branch") or ""
        cmd = ["git", "push", "origin", f"HEAD:{branch}"] if branch else ["git", "push"]
        push = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True, timeout=60,
        )
        return push.returncode == 0
