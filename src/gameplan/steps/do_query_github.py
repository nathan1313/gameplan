"""DoQueryGithubStep — typed gh queries plans can issue mid-run.

Until now the only GitHub read primitive in plans was fetch_issue,
which returns one issue. do_query_github closes the read side:

- issues         → state.query_results: list of {number, title,
                    labels, state, createdAt, ...}
- pulls          → same shape, with mergeable + headRefName
- labels         → state.query_results: list of {name, color, description}
- workflow_runs  → state.query_results: list of {databaseId, name,
                    status, conclusion, createdAt}

This unlocks flows that need to scan a repo:
- Stale-PR reaper (issues older than N days)
- Auto-triage inbox (find issues without triage-complete label)
- Label-aware routing (decide which plan to dispatch)
- CI status polling (for the upcoming do_run_workflow)

State keys read:
    state.query_github_type           "issues"|"pulls"|"labels"|"workflow_runs"
    state.query_github_project        str (e.g. "owner/repo")
    state.query_github_filters        dict (label=, state=, since=, ...)
    state.query_github_limit          int (default 50)
    state.query_github_workflow_name  str (only for workflow_runs type)

State keys written (via StepResult.data):
    query_results, query_count, query_type

Outcomes:
    success         list returned in data['query_results']
    failure         invalid type, 4xx/5xx, or malformed gh output
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any

from gameplan.github import gh_auth_token
from gameplan.step import Step, StepResult, step


_VALID_TYPES = ("issues", "pulls", "labels", "workflow_runs")

_TYPE_FIELDS = {
    "issues": "number,title,labels,state,createdAt,updatedAt,author",
    "pulls": "number,title,labels,state,createdAt,updatedAt,author,headRefName,mergeable,isDraft",
    "labels": "name,color,description",
}

_TYPE_SUBCMD = {
    "issues": "issue",
    "pulls": "pr",
    "labels": "label",
    "workflow_runs": "run",
}


def _run_gh(cmd: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env={"GH_TOKEN": gh_auth_token(), "PATH": os.environ.get("PATH", "")},
    )
    return proc.returncode, proc.stdout, proc.stderr


def _build_cmd(
    qtype: str,
    project: str,
    limit: int,
    filters: dict,
    workflow_name: str | None,
) -> list[str]:
    """Build the gh CLI command for the query."""
    subcmd = _TYPE_SUBCMD[qtype]

    # workflow_runs uses gh api (gh run list lacks --json for the schema we need)
    if qtype == "workflow_runs":
        path = (
            f"repos/{project}/actions/workflows/{workflow_name}/runs"
            if workflow_name
            else f"repos/{project}/actions/runs"
        )
        jq = (
            f".workflow_runs[:{limit}] | map({{"
            "databaseId: .id, "
            "name: .name, "
            "status: .status, "
            "conclusion: .conclusion, "
            "createdAt: .created_at, "
            "updatedAt: .updated_at, "
            "headBranch: .head_branch"
            "}})"
        )
        return ["gh", "api", path, "--jq", jq]

    cmd = ["gh", subcmd, "list", "--repo", project, "--limit", str(limit)]
    cmd.extend(["--json", _TYPE_FIELDS[qtype]])

    if "label" in filters:
        labels = filters["label"]
        if isinstance(labels, list):
            for label in labels:
                cmd.extend(["--label", label])
        else:
            cmd.extend(["--label", str(labels)])

    if "state" in filters:
        cmd.extend(["--state", str(filters["state"])])

    if "since" in filters:
        cmd.extend(["--search", f"created:>{filters['since']}"])

    if "author" in filters:
        cmd.extend(["--author", str(filters["author"])])

    if "assignee" in filters:
        cmd.extend(["--assignee", str(filters["assignee"])])

    if "search" in filters:
        cmd.extend(["--search", str(filters["search"])])

    return cmd


def _parse_output(stdout: str) -> list[Any]:
    stdout = stdout.strip()
    if not stdout or stdout == "null":
        return []
    return json.loads(stdout)


def _validate_state(state: dict) -> StepResult | None:
    """Return StepResult.failure on bad state, None on good state."""
    qtype = state.get("query_github_type")
    if qtype not in _VALID_TYPES:
        return StepResult.failure(
            error=f"query_github_type must be one of {_VALID_TYPES}, got {qtype!r}"
        )

    project = state.get("query_github_project")
    if not project or "/" not in project:
        return StepResult.failure(
            error=f"query_github_project must be 'owner/repo', got {project!r}"
        )

    try:
        int(state.get("query_github_limit", 50))
    except (TypeError, ValueError):
        return StepResult.failure(
            error=f"query_github_limit must be int, got {state.get('query_github_limit')!r}"
        )

    filters = state.get("query_github_filters") or {}
    if not isinstance(filters, dict):
        return StepResult.failure(error="query_github_filters must be a dict")

    if qtype == "workflow_runs":
        wn = state.get("query_github_workflow_name")
        if wn is not None and not isinstance(wn, str):
            return StepResult.failure(
                error=f"query_github_workflow_name must be str, got {type(wn).__name__}"
            )

    return None


@step
class DoQueryGithubStep(Step):
    name = "do_query_github"

    def run(self, state: dict, profiles: list) -> StepResult:
        bad = _validate_state(state)
        if bad is not None:
            return bad

        qtype = state["query_github_type"]
        project = state["query_github_project"]
        limit = int(state.get("query_github_limit", 50))
        filters = state.get("query_github_filters") or {}
        workflow_name = state.get("query_github_workflow_name")

        cmd = _build_cmd(qtype, project, limit, filters, workflow_name)
        rc, out, err = _run_gh(cmd)

        if rc != 0:
            return StepResult.failure(
                error=err.strip() or out.strip() or f"gh returned {rc}",
                gh_cmd=cmd,
            )

        try:
            results = _parse_output(out)
        except json.JSONDecodeError as e:
            return StepResult.failure(
                error=f"gh output not valid JSON: {e}",
                raw_output=out[:500],
            )

        if not isinstance(results, list):
            return StepResult.failure(
                error=f"gh output not a list, got {type(results).__name__}",
                raw_output=out[:500],
            )

        return StepResult.success(
            query_results=results,
            query_count=len(results),
            query_type=qtype,
            project=project,
        )
