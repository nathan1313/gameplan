"""GitHub operations — thin gh-CLI wrapper for gameplan steps.

All step-level GitHub interactions go through this module:
- get_issue, create_pr, push_branch
- issue_labels, comment
- board columns, project status

Wraps `gh` CLI invocations. Retries on 429 with exponential backoff
in `gh_api_query` (from gameplan.github). Public surface does NOT
expose the gh raw output — it returns clean dicts / typed values.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Optional

from gameplan.github import gh_api_query, gh_auth_token


def get_issue(repo: str, issue_number: int) -> dict[str, Any]:
    """Fetch an issue by repo + number. Returns dict with at least
    'title', 'body', 'labels' (list of label dicts), 'state'.
    """
    query = """
        query($owner: String!, $name: String!, $n: Int!) {
            repository(owner: $owner, name: $name) {
                issue(number: $n) {
                    title
                    body
                    state
                    number
                    labels(first: 100) {
                        nodes { name }
                    }
                }
            }
        }
    """
    owner, name = repo.split("/", 1)
    data = gh_api_query(query, {
        "owner": owner, "name": name, "n": issue_number,
    })
    issue = data.get("repository", {}).get("issue", {}) or {}
    if "labels" in issue:
        issue["labels"] = [l.get("name", "") for l in issue["labels"]["nodes"]]
    return issue


def create_pr(
    repo: str,
    branch: str,
    title: str,
    body: str,
    base: str = "main",
    draft: bool = False,
) -> str | None:
    """Open a PR via `gh pr create`. Returns the PR URL or None on failure."""
    cmd = [
        "gh", "pr", "create",
        "--repo", repo,
        "--base", base,
        "--head", branch,
        "--title", title,
        "--body", body,
    ]
    if draft:
        cmd.append("--draft")
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=30,
        )
        if result.returncode == 0:
            url = result.stdout.strip()
            # gh pr create prints the URL
            for line in url.splitlines():
                if line.startswith("https://github.com/"):
                    return line.strip()
            return url
        return None
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None


def push_branch(repo_dir: Path, branch: str) -> bool:
    """Push a branch with `git push`. Returns True on success."""
    cmd = ["git", "push", "-u", "origin", branch]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=60,
            cwd=str(repo_dir),
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def pr_view(repo: str, number: int) -> dict[str, Any]:
    """Fetch PR state for the merge gate. Returns {} on failure.

    Fields: state, isDraft, mergeable, mergeStateStatus, title, url,
    statusCheckRollup (list of {name, status, conclusion}).
    """
    cmd = [
        "gh", "pr", "view", str(number),
        "--repo", repo,
        "--json", "state,isDraft,mergeable,mergeStateStatus,title,url,statusCheckRollup",
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if result.returncode == 0:
            return json.loads(result.stdout)
        return {}
    except (subprocess.TimeoutExpired, FileNotFoundError, json.JSONDecodeError):
        return {}


def mark_pr_ready(repo: str, number: int) -> bool:
    """Convert a draft PR to ready. do_create_pr opens PRs as drafts;
    they must be marked ready before gh will merge them."""
    cmd = ["gh", "pr", "ready", str(number), "--repo", repo]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def merge_pr(
    repo: str,
    number: int,
    method: str = "squash",
    delete_branch: bool = True,
    auto: bool = True,
) -> tuple[bool, str]:
    """Merge a PR. Ported from crewai-pipeline flows/github_ops.py.

    ``auto=True`` adds ``--auto`` so gh waits for required checks and
    merges when they pass — the only way a squash merge succeeds on
    branches with required CI. FALLBACK: when the repo has auto-merge
    disabled at the repo level (the ``enablePullRequestAutoMerge``
    GraphQL error — live bug 2026-08-10 on example-service PR #193),
    retry WITHOUT ``--auto`` as a plain synchronous merge. Only that
    specific error triggers the fallback; auth/conflict/not-found
    errors propagate as real failures.

    Returns ``(success, stderr_or_stdout_tail)``.
    """
    cmd = ["gh", "pr", "merge", str(number), "--repo", repo, f"--{method}"]
    if delete_branch:
        cmd.append("--delete-branch")
    if auto:
        cmd.append("--auto")
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (subprocess.TimeoutExpired, FileNotFoundError) as e:
        return False, str(e)
    if result.returncode != 0 and auto and "enablePullRequestAutoMerge" in result.stderr:
        # Repo-level auto-merge disabled → plain synchronous merge.
        cmd.remove("--auto")
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except (subprocess.TimeoutExpired, FileNotFoundError) as e:
            return False, str(e)
    ok = result.returncode == 0
    tail = (result.stderr or result.stdout or "").strip()[-500:]
    return ok, tail


def comment(repo: str, issue_number: int, body: str) -> bool:
    """Add a comment to an issue. Returns True on success."""
    cmd = [
        "gh", "issue", "comment", str(issue_number),
        "--repo", repo,
        "--body", body,
    ]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=20,
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def add_label(repo: str, issue_number: int, label: str) -> bool:
    """Apply a label to an issue. Returns True on success."""
    cmd = [
        "gh", "issue", "edit", str(issue_number),
        "--repo", repo,
        "--add-label", label,
    ]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=20,
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False