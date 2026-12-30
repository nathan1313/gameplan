"""Tests for do_query_github step.

We mock subprocess.run to fake gh's behavior and assert the step:
- Builds correct gh commands for each query type
- Parses JSON output into list[dict]
- Handles empty results (gh returns "null")
- Validates state keys and returns failure on bad input
- Handles gh non-zero exit codes
- Handles malformed JSON
- Surfaces the gh command in failure data for debugging
"""

from __future__ import annotations

import json
from unittest import mock

import pytest

import gameplan.steps.do_query_github as mod
from gameplan.steps.do_query_github import DoQueryGithubStep


@pytest.fixture(autouse=True)
def _stub_gh_token(monkeypatch):
    monkeypatch.setattr(mod, "gh_auth_token", lambda: "fake-test-token")
    yield


def _fake_proc(returncode: int, stdout: str = "", stderr: str = ""):
    p = mock.Mock()
    p.returncode = returncode
    p.stdout = stdout
    p.stderr = stderr
    return p


# ---------- validation ----------


def test_invalid_type_returns_failure():
    state = {"query_github_type": "banana", "query_github_project": "o/r"}
    r = DoQueryGithubStep().run(state, [])
    assert r.outcome == "failure"
    assert "query_github_type" in r.data["error"]


def test_missing_project_returns_failure():
    state = {"query_github_type": "issues"}
    r = DoQueryGithubStep().run(state, [])
    assert r.outcome == "failure"
    assert "query_github_project" in r.data["error"]


def test_project_without_slash_returns_failure():
    state = {"query_github_type": "issues", "query_github_project": "noslash"}
    r = DoQueryGithubStep().run(state, [])
    assert r.outcome == "failure"
    assert "owner/repo" in r.data["error"]


def test_non_int_limit_returns_failure():
    state = {
        "query_github_type": "issues",
        "query_github_project": "o/r",
        "query_github_limit": "fifty",
    }
    r = DoQueryGithubStep().run(state, [])
    assert r.outcome == "failure"
    assert "limit" in r.data["error"]


def test_non_dict_filters_returns_failure():
    state = {
        "query_github_type": "issues",
        "query_github_project": "o/r",
        "query_github_filters": "not-a-dict",
    }
    r = DoQueryGithubStep().run(state, [])
    assert r.outcome == "failure"
    assert "filters" in r.data["error"]


# ---------- issues ----------


def test_query_issues_success():
    fake = json.dumps([
        {"number": 1, "title": "Bug A", "labels": [{"name": "bug"}], "state": "OPEN"},
        {"number": 2, "title": "Bug B", "labels": [], "state": "OPEN"},
    ])
    state = {"query_github_type": "issues", "query_github_project": "o/r"}
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(0, stdout=fake),
    ) as mr:
        r = DoQueryGithubStep().run(state, [])
    cmd = mr.call_args[0][0]
    assert cmd[:3] == ["gh", "issue", "list"]
    assert "--repo" in cmd
    assert "o/r" in cmd
    assert "--json" in cmd
    assert r.outcome == "success"
    assert r.data["query_count"] == 2
    assert r.data["query_type"] == "issues"
    assert r.data["query_results"][0]["number"] == 1


def test_query_issues_with_label_filter():
    fake = "[]"
    state = {
        "query_github_type": "issues",
        "query_github_project": "o/r",
        "query_github_filters": {"label": "bug"},
    }
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(0, stdout=fake),
    ) as mr:
        DoQueryGithubStep().run(state, [])
    cmd = mr.call_args[0][0]
    assert "--label" in cmd
    assert "bug" in cmd


def test_query_issues_with_label_list():
    fake = "[]"
    state = {
        "query_github_type": "issues",
        "query_github_project": "o/r",
        "query_github_filters": {"label": ["bug", "p1"]},
    }
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(0, stdout=fake),
    ) as mr:
        DoQueryGithubStep().run(state, [])
    cmd = mr.call_args[0][0]
    labels_idx = [i for i, x in enumerate(cmd) if x == "--label"]
    assert len(labels_idx) == 2
    assert cmd[labels_idx[0] + 1] == "bug"
    assert cmd[labels_idx[1] + 1] == "p1"


def test_query_issues_with_state_filter():
    state = {
        "query_github_type": "issues",
        "query_github_project": "o/r",
        "query_github_filters": {"state": "closed"},
    }
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(0, stdout="[]"),
    ) as mr:
        DoQueryGithubStep().run(state, [])
    cmd = mr.call_args[0][0]
    assert "--state" in cmd
    assert "closed" in cmd


# ---------- pulls ----------


def test_query_pulls_includes_mergeable_field():
    fake = json.dumps([{"number": 5, "title": "PR", "mergeable": "MERGEABLE"}])
    state = {"query_github_type": "pulls", "query_github_project": "o/r"}
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(0, stdout=fake),
    ) as mr:
        r = DoQueryGithubStep().run(state, [])
    cmd = mr.call_args[0][0]
    assert cmd[:3] == ["gh", "pr", "list"]
    # verify pulls include mergeable in --json
    json_idx = cmd.index("--json")
    fields = cmd[json_idx + 1]
    assert "mergeable" in fields
    assert r.outcome == "success"
    assert r.data["query_results"][0]["mergeable"] == "MERGEABLE"


# ---------- labels ----------


def test_query_labels_success():
    fake = json.dumps([
        {"name": "bug", "color": "ff0000", "description": "Things are broken"},
        {"name": "p1", "color": "00ff00", "description": "High priority"},
    ])
    state = {"query_github_type": "labels", "query_github_project": "o/r"}
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(0, stdout=fake),
    ) as mr:
        r = DoQueryGithubStep().run(state, [])
    cmd = mr.call_args[0][0]
    assert cmd[:3] == ["gh", "label", "list"]
    assert r.outcome == "success"
    assert r.data["query_count"] == 2
    assert r.data["query_results"][1]["name"] == "p1"


# ---------- workflow_runs ----------


def test_query_workflow_runs_uses_gh_api():
    fake = json.dumps([{"databaseId": 100, "name": "CI", "status": "completed", "conclusion": "success"}])
    state = {
        "query_github_type": "workflow_runs",
        "query_github_project": "o/r",
        "query_github_workflow_name": "ci.yml",
    }
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(0, stdout=fake),
    ) as mr:
        r = DoQueryGithubStep().run(state, [])
    cmd = mr.call_args[0][0]
    assert cmd[:2] == ["gh", "api"]
    assert "repos/o/r/actions/workflows/ci.yml/runs" in cmd
    assert "--jq" in cmd
    assert r.outcome == "success"
    assert r.data["query_results"][0]["databaseId"] == 100


def test_query_workflow_runs_all_runs():
    fake = "[]"
    state = {
        "query_github_type": "workflow_runs",
        "query_github_project": "o/r",
    }
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(0, stdout=fake),
    ) as mr:
        DoQueryGithubStep().run(state, [])
    cmd = mr.call_args[0][0]
    assert "repos/o/r/actions/runs" in " ".join(cmd)


# ---------- gh failure / parse failure ----------


def test_gh_non_zero_returns_failure_with_cmd():
    state = {"query_github_type": "issues", "query_github_project": "o/r"}
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(1, stderr="gh: not found"),
    ):
        r = DoQueryGithubStep().run(state, [])
    assert r.outcome == "failure"
    assert "not found" in r.data["error"]
    assert "gh_cmd" in r.data


def test_gh_empty_output_returns_empty_list():
    state = {"query_github_type": "issues", "query_github_project": "o/r"}
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(0, stdout=""),
    ):
        r = DoQueryGithubStep().run(state, [])
    assert r.outcome == "success"
    assert r.data["query_results"] == []
    assert r.data["query_count"] == 0


def test_gh_null_output_returns_empty_list():
    """gh prints 'null' for empty results of jq queries."""
    state = {"query_github_type": "issues", "query_github_project": "o/r"}
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(0, stdout="null"),
    ):
        r = DoQueryGithubStep().run(state, [])
    assert r.outcome == "success"
    assert r.data["query_results"] == []


def test_malformed_json_returns_failure_with_raw():
    state = {"query_github_type": "issues", "query_github_project": "o/r"}
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(0, stdout="{not json"),
    ):
        r = DoQueryGithubStep().run(state, [])
    assert r.outcome == "failure"
    assert "not valid JSON" in r.data["error"]
    assert "raw_output" in r.data


def test_non_list_json_returns_failure():
    state = {"query_github_type": "issues", "query_github_project": "o/r"}
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(0, stdout=json.dumps({"oops": "dict instead of list"})),
    ):
        r = DoQueryGithubStep().run(state, [])
    assert r.outcome == "failure"
    assert "not a list" in r.data["error"]


# ---------- limit ----------


def test_query_limit_default_is_50():
    state = {"query_github_type": "issues", "query_github_project": "o/r"}
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(0, stdout="[]"),
    ) as mr:
        DoQueryGithubStep().run(state, [])
    cmd = mr.call_args[0][0]
    assert "--limit" in cmd
    assert cmd[cmd.index("--limit") + 1] == "50"


def test_query_limit_honored():
    state = {
        "query_github_type": "issues",
        "query_github_project": "o/r",
        "query_github_limit": 5,
    }
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(0, stdout="[]"),
    ) as mr:
        DoQueryGithubStep().run(state, [])
    cmd = mr.call_args[0][0]
    assert cmd[cmd.index("--limit") + 1] == "5"


# ---------- since filter ----------


def test_query_issues_with_since_filter():
    state = {
        "query_github_type": "issues",
        "query_github_project": "o/r",
        "query_github_filters": {"since": "2025-01-01"},
    }
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(0, stdout="[]"),
    ) as mr:
        DoQueryGithubStep().run(state, [])
    cmd = mr.call_args[0][0]
    assert "--search" in cmd
    assert "created:>2025-01-01" in cmd


# ---------- unknown filter is silently dropped ----------


def test_unknown_filter_key_silently_dropped():
    """Forward-compat: unknown filter keys shouldn't crash."""
    state = {
        "query_github_type": "issues",
        "query_github_project": "o/r",
        "query_github_filters": {"label": "bug", "future_field": "v2-only"},
    }
    with mock.patch(
        "gameplan.steps.do_query_github.subprocess.run",
        return_value=_fake_proc(0, stdout="[]"),
    ):
        r = DoQueryGithubStep().run(state, [])
    assert r.outcome == "success"
