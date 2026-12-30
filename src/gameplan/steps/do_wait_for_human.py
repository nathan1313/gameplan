"""DoWaitForHumanStep — synchronously wait on an operator reply.

Until now do_halt bailed out of the plan and the operator had
to manually restart. This step posts a question to the issue,
polls for a comment reply, and continues the plan when matched
(or halts with needs_human if the timeout fires).

State keys read:
    state.wait_for_human_project           str (e.g. "owner/repo")
    state.wait_for_human_ticket_id         int
    state.wait_for_human_question          str (the question, posted as a comment)
    state.wait_for_human_options           list[str] (optional — if provided, formats
                                                as a numbered list and expects reply
                                                to match one of them)
    state.wait_for_human_expected_author   str (optional — default: any project
                                                collaborator; if set, only that
                                                author counts)
    state.wait_for_human_timeout_seconds   int (default 86400 = 24h)
    state.wait_for_human_poll_interval     int (default 60)

State keys written (via StepResult.data):
    question_url            URL of the question comment
    matched_author          str (login of who replied)
    matched_body            str (full reply body)
    matched_option          str (when options matched, the chosen option)
    elapsed_seconds         float

Outcomes:
    success         reply matched within timeout
    failure         invalid state, gh failure, or invalid reply format
    needs_human     timeout fired without a matching reply
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from typing import Optional

from gameplan.github import gh_auth_token
from gameplan.step import Step, StepResult, step


_DEFAULT_TIMEOUT = 86400
_DEFAULT_POLL = 60


def _run_gh(cmd: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env={"GH_TOKEN": gh_auth_token(), "PATH": os.environ.get("PATH", "")},
    )
    return proc.returncode, proc.stdout, proc.stderr


def _validate_state(state: dict) -> StepResult | None:
    project = state.get("wait_for_human_project")
    if not project or "/" not in project:
        return StepResult.failure(
            error=f"wait_for_human_project must be 'owner/repo', got {project!r}"
        )

    ticket_id = state.get("wait_for_human_ticket_id")
    if ticket_id is None:
        return StepResult.failure(error="wait_for_human_ticket_id is required")
    try:
        int(ticket_id)
    except (TypeError, ValueError):
        return StepResult.failure(
            error=f"wait_for_human_ticket_id must be int, got {ticket_id!r}"
        )

    question = state.get("wait_for_human_question")
    if not question or not isinstance(question, str):
        return StepResult.failure(
            error=f"wait_for_human_question is required and must be str, got {question!r}"
        )

    options = state.get("wait_for_human_options")
    if options is not None and not isinstance(options, list):
        return StepResult.failure(
            error=f"wait_for_human_options must be list[str], got {type(options).__name__}"
        )
    if options is not None:
        for opt in options:
            if not isinstance(opt, str):
                return StepResult.failure(
                    error=f"wait_for_human_options entries must be str, got {type(opt).__name__}"
                )

    expected_author = state.get("wait_for_human_expected_author")
    if expected_author is not None and not isinstance(expected_author, str):
        return StepResult.failure(
            error=f"wait_for_human_expected_author must be str, got {type(expected_author).__name__}"
        )

    try:
        int(state.get("wait_for_human_timeout_seconds", _DEFAULT_TIMEOUT))
        int(state.get("wait_for_human_poll_interval", _DEFAULT_POLL))
    except (TypeError, ValueError):
        return StepResult.failure(
            error="wait_for_human_timeout_seconds and wait_for_human_poll_interval must be int"
        )

    return None


def _format_question(question: str, options: list[str] | None) -> str:
    if not options:
        return question
    body = question + "\n\n"
    for i, opt in enumerate(options, 1):
        body += f"{i}. {opt}\n"
    body += "\nReply with the option number or text."
    return body


def _post_question(project: str, ticket_id: int, body: str) -> tuple[bool, str, Optional[str]]:
    cmd = [
        "gh", "issue", "comment", str(ticket_id),
        "--repo", project,
        "--body", body,
    ]
    rc, out, err = _run_gh(cmd)
    if rc != 0:
        return False, err.strip() or out.strip() or f"gh returned {rc}", None
    m = re.search(r"https://github\.com/\S+", out.strip())
    return True, out.strip(), m.group(0) if m else None


def _fetch_comments_after(project: str, ticket_id: int, since_iso: str) -> list[dict]:
    """Fetch issue comments newer than since_iso (ISO 8601)."""
    cmd = [
        "gh", "api",
        f"repos/{project}/issues/{ticket_id}/comments",
        "--jq", ".[] | select(.created_at > \"" + since_iso + "\") | {id: .id, body: .body, author: .user.login, created_at: .created_at}",
    ]
    rc, out, err = _run_gh(cmd)
    if rc != 0:
        return []
    # gh -o template returns NDJSON (one object per line); parse each
    comments = []
    for line in out.strip().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            comments.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return comments


def _match_reply(comment: dict, options: list[str] | None, expected_author: str | None) -> Optional[str]:
    """Return the matched option if the comment is a valid reply, else None."""
    if expected_author and comment.get("author") != expected_author:
        return None
    body = (comment.get("body") or "").strip()
    if not body:
        return None
    if not options:
        return body
    # Try by number first (e.g. "1", "2.")
    m = re.match(r"^\s*(\d+)\s*\.?\s*$", body)
    if m:
        idx = int(m.group(1)) - 1
        if 0 <= idx < len(options):
            return options[idx]
    # Try case-insensitive match
    body_lower = body.lower()
    for opt in options:
        if opt.lower() in body_lower:
            return opt
    return None


@step
class DoWaitForHumanStep(Step):
    name = "do_wait_for_human"

    def run(self, state: dict, profiles: list) -> StepResult:
        bad = _validate_state(state)
        if bad is not None:
            return bad

        project = state["wait_for_human_project"]
        ticket_id = int(state["wait_for_human_ticket_id"])
        question = state["wait_for_human_question"]
        options = state.get("wait_for_human_options")
        expected_author = state.get("wait_for_human_expected_author")
        timeout = int(state.get("wait_for_human_timeout_seconds", _DEFAULT_TIMEOUT))
        poll_interval = int(state.get("wait_for_human_poll_interval", _DEFAULT_POLL))

        # Post the question
        body = _format_question(question, options)
        ok, msg, question_url = _post_question(project, ticket_id, body)
        if not ok:
            return StepResult.failure(
                error=f"could not post question: {msg}",
                project=project,
                ticket_id=ticket_id,
            )

        posted_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        deadline = time.monotonic() + timeout
        started_at = time.monotonic()

        while time.monotonic() < deadline:
            comments = _fetch_comments_after(project, ticket_id, posted_at)
            for comment in comments:
                matched = _match_reply(comment, options, expected_author)
                if matched is not None:
                    return StepResult.success(
                        question_url=question_url,
                        matched_author=comment.get("author"),
                        matched_body=comment.get("body"),
                        matched_option=matched if options else None,
                        options=options,
                        elapsed_seconds=time.monotonic() - started_at,
                        project=project,
                        ticket_id=ticket_id,
                    )
            time.sleep(poll_interval)

        return StepResult(
            outcome="needs_human",
            data={
                "reason": "no_reply_within_timeout",
                "question_url": question_url,
                "timeout_seconds": timeout,
                "elapsed_seconds": time.monotonic() - started_at,
                "project": project,
                "ticket_id": ticket_id,
            },
        )
