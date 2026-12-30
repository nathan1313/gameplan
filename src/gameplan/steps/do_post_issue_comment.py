"""DoPostIssueCommentStep — post a comment on a GitHub issue.

Used to write status back to the issue tracker mid-plan:
"Auto-fix started, ETA ~20 minutes", "Validation failed,
retrying with reframed prompt", "Plan halted: please review".

State keys read:
    state.post_comment_project      str, required (e.g. "owner/repo")
    state.post_comment_ticket_id    int, required
    state.post_comment_body         str, required

State keys written (via StepResult.data, persisted to state.steps[<id>]):
    comment_url, comment_id

Outcomes:
    success         comment posted; data has comment_url, comment_id
    failure         4xx / 5xx from gh
"""

from __future__ import annotations

import json
import re
import subprocess
from typing import Optional

from gameplan.github import gh_auth_token
from gameplan.step import Step, StepResult, step


_MAX_BODY_BYTES = 65_000  # GitHub rejects >65,536 with a clear error


def _validate_state(state: dict) -> Optional[StepResult]:
    project = state.get("post_comment_project")
    if not project:
        return StepResult.failure(error="state.post_comment_project is required")
    if "/" not in project:
        return StepResult.failure(
            error=f"post_comment_project must be 'owner/repo', got {project!r}"
        )

    ticket_id = state.get("post_comment_ticket_id")
    if ticket_id is None:
        return StepResult.failure(error="state.post_comment_ticket_id is required")
    try:
        ticket_id = int(ticket_id)
    except (TypeError, ValueError):
        return StepResult.failure(
            error=f"post_comment_ticket_id must be int, got {ticket_id!r}"
        )

    body = state.get("post_comment_body")
    if not body:
        return StepResult.failure(error="state.post_comment_body is required")
    if not isinstance(body, str):
        return StepResult.failure(
            error=f"post_comment_body must be str, got {type(body).__name__}"
        )

    return None


def _post_comment(
    project: str, ticket_id: int, body: str
) -> tuple[bool, str, Optional[str], Optional[int]]:
    """Run `gh issue comment`. Returns (success, message, url, comment_id)."""
    if len(body.encode("utf-8")) > _MAX_BODY_BYTES:
        return (
            False,
            f"comment body exceeds {_MAX_BODY_BYTES} bytes",
            None,
            None,
        )

    cmd = [
        "gh",
        "issue",
        "comment",
        str(ticket_id),
        "--repo",
        project,
        "--body",
        body,
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env={"GH_TOKEN": gh_auth_token(), "PATH": __import__("os").environ.get("PATH", "")},
    )

    if proc.returncode != 0:
        return (False, proc.stderr.strip() or proc.stdout.strip(), None, None)

    # gh prints the comment URL on stdout, e.g.
    # https://github.com/owner/repo/issues/42#issuecomment-1234567890
    out = proc.stdout.strip()
    url_match = re.match(r"(https://github\.com/\S+)", out)
    url = url_match.group(1) if url_match else None
    cid_match = re.search(r"issuecomment-(\d+)", out) if url else None
    cid = int(cid_match.group(1)) if cid_match else None
    return (True, out, url, cid)


@step
class DoPostIssueCommentStep(Step):
    name = "do_post_issue_comment"

    def run(self, state: dict, profiles: list) -> StepResult:
        err = _validate_state(state)
        if err is not None:
            return err

        body = state["post_comment_body"]
        ok, msg, url, cid = _post_comment(
            state["post_comment_project"],
            int(state["post_comment_ticket_id"]),
            body,
        )

        if not ok:
            return StepResult.failure(
                error=msg,
                project=state["post_comment_project"],
                ticket_id=int(state["post_comment_ticket_id"]),
            )

        return StepResult.success(
            comment_url=url,
            comment_id=cid,
            project=state["post_comment_project"],
            ticket_id=int(state["post_comment_ticket_id"]),
            body_length=len(body.encode("utf-8")),
        )


