"""FetchIssueStep — fetch issue metadata from GitHub.

Pure verb: pulls title, body, labels for the ticket. Populates
state.issue. Resume hydration is handled by Runner.run() pre-loop
in resume.py; this step does not carry that bag.

Profile: optional. Pass an empty profile list if no model call
is needed (most pipelines don't need an LLM for this).
"""

from __future__ import annotations

from typing import Any

from gameplan.step import Step, step
from gameplan.steps._helpers.results import FetchIssueResult

# Prompt budget for the injected openspec plan. Generous enough for
# a real proposal+design+tasks+spec, small enough to leave the
# coder most of its context window.
_OPENSPEC_CONTEXT_MAX_CHARS = 12_000

# Artifact load order — proposal/design/tasks first (the "why" and
# the "how"), specs after.
_OPENSPEC_ARTIFACT_ORDER = ("proposal.md", "design.md", "tasks.md")


def load_openspec_context(project_dir: str, ticket_id: int) -> str:
    """Render the issue's openspec change as a prompt section.

    The batch/interactive planners write
    `openspec/changes/issue-<N>/` into the operator's MAIN checkout
    (uncommitted) — so this reads project_dir, never the worktree.
    Empty string when the change doesn't exist: unplanned issues
    run from the raw ticket, exactly as before.
    """
    from pathlib import Path

    change = (
        Path(project_dir) / "openspec" / "changes" / f"issue-{ticket_id}"
    )
    if not change.is_dir():
        return ""
    paths: list[Path] = [
        change / name
        for name in _OPENSPEC_ARTIFACT_ORDER
        if (change / name).is_file()
    ]
    specs = change / "specs"
    if specs.is_dir():
        paths.extend(sorted(specs.glob("*/spec.md")))
    if not paths:
        return ""
    parts = [f"## OpenSpec plan (change issue-{ticket_id})",
             "This ticket has an agreed plan. Implement to the plan; "
             "the issue body below is context, the plan is the contract."]
    budget = _OPENSPEC_CONTEXT_MAX_CHARS
    for p in paths:
        try:
            text = p.read_text(errors="replace").strip()
        except OSError:
            continue
        rel = p.relative_to(change)
        chunk = f"\n### {rel}\n{text}\n"
        if len(chunk) > budget:
            chunk = chunk[:budget] + "\n[truncated]"
        parts.append(chunk)
        budget -= len(chunk)
        if budget <= 0:
            break
    return "\n".join(parts)


@step
class FetchIssueStep(Step):
    name = "fetch_issue"
    # Issue #103: fetch's OUTCOME contract (no model call — these
    # come from the GitHub API result classification).
    EXPECTED_OUTCOMES = ("fetched", "failed")

    def run(self, state: dict[str, Any], profiles: list[Any]) -> FetchIssueResult:
        repo = state.get("project", "")  # e.g. "owner/repo"
        ticket_id = state.get("ticket_id")
        if not repo or not ticket_id:
            return FetchIssueResult(
                issue_number=int(ticket_id or 0),
                outcome="failed",
                title="",
                body="",
            )

        from gameplan.gh_ops import get_issue  # late import: gh requires PAT at import time
        issue = get_issue(repo=repo, issue_number=int(ticket_id))
        title = issue.get("title", "")
        body = issue.get("body", "")
        labels = issue.get("labels", [])
        # If this issue was planned (interactive or batch), pull the
        # openspec change into state so do_attempt_fix implements to
        # the plan, not just the raw ticket.
        openspec_context = ""
        project_dir = state.get("project_dir")
        if project_dir:
            openspec_context = load_openspec_context(
                str(project_dir), int(ticket_id),
            )
        return FetchIssueResult(
            issue_number=int(ticket_id),
            title=title,
            body=body,
            labels=labels,
            project_repo=repo,
            outcome="fetched",
            openspec_context=openspec_context,
        )