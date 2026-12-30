"""DoCreatePrStep — push the branch and open the PR.

Pure verb: validate (branch exists, has diff), push, open PR, return
CreatePrResult.

Empty-diff guard: refuses to open a PR with an empty diff (catches
the failure mode where the coder reported already-fixed citing a
stale branch). When the diff is empty, returns outcome="skipped"
and lets the runner decide (typically escalate to needs-human).

Discovery path: when ValidateFixResult.is_on_main is True, the
validator confirmed the fix is on origin/main — no PR needed,
marking outcome="fixed" so the runner can finalize.
"""

from __future__ import annotations

from typing import Any

from gameplan.step import Step, step
from gameplan.steps._helpers.results import CreatePrResult


@step
class DoCreatePrStep(Step):
    name = "do_create_pr"
    # Issue #103: PR-step's OUTCOME contract (no model call).
    EXPECTED_OUTCOMES = ("fixed", "skipped", "failed")

    def run(self, state: dict[str, Any], profiles: list[Any]) -> CreatePrResult:
        branch = state.get("branch", "")
        repo = state.get("project", "")
        ticket_id = state.get("ticket_id")
        title = state.get("title", "")
        body = state.get("body", "")

        if not branch:
            return CreatePrResult(outcome="failed", summary="no branch in state")
        if not repo:
            return CreatePrResult(outcome="failed", summary="no project in state")

        # Discovery path: validator said it's on main, no PR needed.
        # ValidateFixResult carries this as is_on_main; older state
        # dicts used validator_discovered_on_main. Accept both.
        if state.get("validator_discovered_on_main") or state.get("is_on_main"):
            return CreatePrResult(
                outcome="fixed",
                summary="on-main discovery verified, no PR needed",
                branch=branch,
            )

        from gameplan.gh_ops import create_pr, push_branch
        from gameplan.branch import get_branch_diff, is_empty_diff

        worktree = state.get("worktree_path")
        if not worktree:
            return CreatePrResult(outcome="failed", summary="no worktree in state")

        # Empty-diff guard
        if is_empty_diff(Path := __import__("pathlib").Path(str(worktree)), branch):
            return CreatePrResult(
                outcome="skipped",
                summary=f"empty diff on {branch}; refusing empty PR",
                branch=branch,
            )

        # Push, then create PR
        if not push_branch(Path, branch):
            return CreatePrResult(outcome="failed", summary="git push failed", branch=branch)

        url = create_pr(
            repo=repo,
            branch=branch,
            title=f"fix(#{ticket_id}): {title[:60]}",
            body=f"Closes #{ticket_id}\n\n{body}",
            # Draft status is plan policy (step field draft_pr,
            # default True). What happens after the PR exists —
            # human review or do_merge_pr — is the plan's business,
            # not this step's.
            draft=bool(state.get("draft_pr", True)),
        )
        if url:
            return CreatePrResult(outcome="fixed", pr_url=url, branch=branch)
        return CreatePrResult(
            outcome="failed",
            summary="gh pr create returned no URL",
            branch=branch,
        )