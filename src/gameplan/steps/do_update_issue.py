"""DoUpdateIssueStep — set labels / state / state-reason on a GitHub issue.

Sibling of do_post_issue_comment. Uses gh issue edit.

State keys read:
    state.update_issue_project          str, required (e.g. "owner/repo")
    state.update_issue_ticket_id        int, required
    state.update_issue_labels_add       list[str], optional
    state.update_issue_labels_remove    list[str], optional
    state.update_issue_state            "open"|"closed", optional
    state.update_issue_state_reason     str, optional ("not_planned" | "completed" | "reopened")

State keys written (via StepResult.data):
    labels_added, labels_removed, state, state_reason,
    post_edit_labels, post_edit_state

Outcomes:
    success         edit applied; data has labels_added/removed and post-edit state
    failure         4xx / 5xx from gh, or no changes specified
"""

from __future__ import annotations

import json
import subprocess
import os

from gameplan.github import gh_auth_token
from gameplan.step import Step, StepResult, step


@step
class DoUpdateIssueStep(Step):
    name = "do_update_issue"

    def run(self, state: dict, profiles: list) -> StepResult:
        project = state.get("update_issue_project")
        if not project or "/" not in project:
            return StepResult.failure(
                error=f"state.update_issue_project must be 'owner/repo', got {project!r}"
            )

        ticket_id = state.get("update_issue_ticket_id")
        if ticket_id is None:
            return StepResult.failure(error="state.update_issue_ticket_id is required")
        try:
            ticket_id = int(ticket_id)
        except (TypeError, ValueError):
            return StepResult.failure(
                error=f"update_issue_ticket_id must be int, got {ticket_id!r}"
            )

        labels_add = state.get("update_issue_labels_add") or []
        labels_remove = state.get("update_issue_labels_remove") or []
        new_state = state.get("update_issue_state")  # "open" | "closed" | None
        reason = state.get("update_issue_state_reason")

        if not (labels_add or labels_remove or new_state):
            return StepResult.failure(
                error="at least one of labels_add, labels_remove, or state must be set"
            )

        cmd = ["gh", "issue", "edit", str(ticket_id), "--repo", project]
        for label in labels_add:
            cmd.extend(["--add-label", label])
        for label in labels_remove:
            cmd.extend(["--remove-label", label])
        if new_state:
            cmd.extend(["--state", new_state])
        if reason:
            cmd.extend(["--state-reason", reason])

        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            env={"GH_TOKEN": gh_auth_token(), "PATH": __import__("os").environ.get("PATH", "")},
        )

        if proc.returncode != 0:
            return StepResult.failure(
                error=proc.stderr.strip() or proc.stdout.strip(),
                project=project,
                ticket_id=ticket_id,
            )

        # gh issue edit doesn't print JSON; fetch to get post-edit state.
        try:
            verify = subprocess.run(
                [
                    "gh", "issue", "view", str(ticket_id), "--repo", project,
                    "--json", "state,stateReason,labels",
                ],
                capture_output=True, text=True,
                env={"GH_TOKEN": gh_auth_token(), "PATH": __import__("os").environ.get("PATH", "")},
            )
            post = json.loads(verify.stdout) if verify.returncode == 0 else {}
        except (json.JSONDecodeError, KeyError):
            post = {}

        return StepResult.success(
            project=project,
            ticket_id=ticket_id,
            labels_added=list(labels_add),
            labels_removed=list(labels_remove),
            state=new_state,
            state_reason=reason,
            post_edit_labels=[l.get("name") for l in post.get("labels", [])],
            post_edit_state=post.get("state"),
        )
