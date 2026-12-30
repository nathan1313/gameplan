"""Tests for do_post_issue_comment and do_update_issue steps.

These mock subprocess.run to fake `gh` calls. The real gh CLI
is not invoked — we verify the args constructed and the response
parsing, not the network side.
"""

from __future__ import annotations

from unittest import mock

import pytest
from unittest import mock

import gameplan.steps.do_post_issue_comment as post_mod
import gameplan.steps.do_update_issue as update_mod

# gh_auth_token() shells out — mock it everywhere so tests don't hit gh CLI.
@pytest.fixture(autouse=True)
def _stub_gh_token(monkeypatch):
    monkeypatch.setattr(post_mod, "gh_auth_token", lambda: "fake-test-token")
    monkeypatch.setattr(update_mod, "gh_auth_token", lambda: "fake-test-token")
    yield


from gameplan.steps.do_post_issue_comment import DoPostIssueCommentStep
from gameplan.steps.do_update_issue import DoUpdateIssueStep


def _fake_proc(returncode: int, stdout: str = "", stderr: str = ""):
    p = mock.Mock()
    p.returncode = returncode
    p.stdout = stdout
    p.stderr = stderr
    return p


# ---------- do_post_issue_comment ----------


def test_post_comment_missing_project_returns_failure():
    state = {"post_comment_ticket_id": 1, "post_comment_body": "hi"}
    r = DoPostIssueCommentStep().run(state, [])
    assert r.outcome == "failure"
    assert "post_comment_project" in r.data["error"]


def test_post_comment_invalid_project_format_returns_failure():
    state = {
        "post_comment_project": "no-slash",
        "post_comment_ticket_id": 1,
        "post_comment_body": "hi",
    }
    r = DoPostIssueCommentStep().run(state, [])
    assert r.outcome == "failure"
    assert "owner/repo" in r.data["error"]


def test_post_comment_missing_ticket_id_returns_failure():
    state = {"post_comment_project": "o/r", "post_comment_body": "hi"}
    r = DoPostIssueCommentStep().run(state, [])
    assert r.outcome == "failure"
    assert "ticket_id" in r.data["error"]


def test_post_comment_non_int_ticket_id_returns_failure():
    state = {
        "post_comment_project": "o/r",
        "post_comment_ticket_id": "abc",
        "post_comment_body": "hi",
    }
    r = DoPostIssueCommentStep().run(state, [])
    assert r.outcome == "failure"
    assert "must be int" in r.data["error"]


def test_post_comment_missing_body_returns_failure():
    state = {"post_comment_project": "o/r", "post_comment_ticket_id": 1}
    r = DoPostIssueCommentStep().run(state, [])
    assert r.outcome == "failure"
    assert "body" in r.data["error"]


def test_post_comment_success_returns_url_and_id():
    state = {
        "post_comment_project": "nathan1313/gameplan",
        "post_comment_ticket_id": 42,
        "post_comment_body": "🤖 Auto-fix started",
    }
    fake_url = "https://github.com/nathan1313/gameplan/issues/42#issuecomment-1234567890"
    with mock.patch(
        "gameplan.steps.do_post_issue_comment.subprocess.run",
        return_value=_fake_proc(0, stdout=fake_url),
    ):
        r = DoPostIssueCommentStep().run(state, [])
    assert r.outcome == "success"
    assert r.data["comment_url"] == fake_url
    assert r.data["comment_id"] == 1234567890
    assert r.data["ticket_id"] == 42
    assert r.data["body_length"] == len("🤖 Auto-fix started".encode("utf-8"))


def test_post_comment_gh_failure_returns_failure_with_stderr():
    state = {
        "post_comment_project": "o/r",
        "post_comment_ticket_id": 1,
        "post_comment_body": "hi",
    }
    with mock.patch(
        "gameplan.steps.do_post_issue_comment.subprocess.run",
        return_value=_fake_proc(1, stderr="gh: not logged in"),
    ):
        r = DoPostIssueCommentStep().run(state, [])
    assert r.outcome == "failure"
    assert "not logged in" in r.data["error"]


def test_post_comment_oversized_body_returns_failure():
    state = {
        "post_comment_project": "o/r",
        "post_comment_ticket_id": 1,
        "post_comment_body": "x" * 70_000,
    }
    r = DoPostIssueCommentStep().run(state, [])
    assert r.outcome == "failure"
    assert "exceeds" in r.data["error"]


def test_post_comment_constructs_correct_gh_args():
    state = {
        "post_comment_project": "example/project",
        "post_comment_ticket_id": 7,
        "post_comment_body": "ping",
    }
    with mock.patch(
        "gameplan.steps.do_post_issue_comment.subprocess.run",
        return_value=_fake_proc(0, stdout="https://x"),
    ) as mr:
        DoPostIssueCommentStep().run(state, [])
    cmd = mr.call_args[0][0]
    assert cmd[:5] == ["gh", "issue", "comment", "7", "--repo"]
    assert cmd[5] == "example/project"
    assert "--body" in cmd
    assert "ping" in cmd


def test_post_comment_unparseable_url_still_succeeds():
    """If gh returns something we don't recognize, we still return success
    with url=None. Downstream code can decide how to handle that."""
    state = {
        "post_comment_project": "o/r",
        "post_comment_ticket_id": 1,
        "post_comment_body": "hi",
    }
    with mock.patch(
        "gameplan.steps.do_post_issue_comment.subprocess.run",
        return_value=_fake_proc(0, stdout="OK (no url printed)"),
    ):
        r = DoPostIssueCommentStep().run(state, [])
    assert r.outcome == "success"
    assert r.data["comment_url"] is None
    assert r.data["comment_id"] is None


# ---------- do_update_issue ----------


def test_update_issue_missing_project_returns_failure():
    state = {"update_issue_ticket_id": 1, "update_issue_labels_add": ["bug"]}
    r = DoUpdateIssueStep().run(state, [])
    assert r.outcome == "failure"


def test_update_issue_no_changes_returns_failure():
    state = {"update_issue_project": "o/r", "update_issue_ticket_id": 1}
    r = DoUpdateIssueStep().run(state, [])
    assert r.outcome == "failure"
    assert "at least one" in r.data["error"]


def test_update_issue_adds_labels():
    state = {
        "update_issue_project": "example/project",
        "update_issue_ticket_id": 5,
        "update_issue_labels_add": ["auto-fix", "in-progress"],
    }
    fake_view = _fake_proc(0, stdout='{"state":"open","labels":[],"stateReason":""}')
    with mock.patch(
        "gameplan.steps.do_update_issue.subprocess.run",
        side_effect=[_fake_proc(0), fake_view],
    ) as mr:
        r = DoUpdateIssueStep().run(state, [])
    edit_cmd = mr.call_args_list[0][0][0]
    assert "--add-label" in edit_cmd
    assert "auto-fix" in edit_cmd
    assert "in-progress" in edit_cmd
    assert r.outcome == "success"
    assert r.data["labels_added"] == ["auto-fix", "in-progress"]


def test_update_issue_removes_labels():
    state = {
        "update_issue_project": "example/project",
        "update_issue_ticket_id": 5,
        "update_issue_labels_remove": ["needs-triage"],
    }
    with mock.patch(
        "gameplan.steps.do_update_issue.subprocess.run",
        return_value=_fake_proc(0),
    ):
        r = DoUpdateIssueStep().run(state, [])
    assert r.outcome == "success"
    assert r.data["labels_removed"] == ["needs-triage"]


def test_update_issue_closes_with_reason():
    state = {
        "update_issue_project": "example/project",
        "update_issue_ticket_id": 5,
        "update_issue_state": "closed",
        "update_issue_state_reason": "not_planned",
    }
    fake_view = _fake_proc(0, stdout='{"state":"closed","labels":[],"stateReason":"not_planned"}')
    with mock.patch(
        "gameplan.steps.do_update_issue.subprocess.run",
        side_effect=[_fake_proc(0), fake_view],
    ) as mr:
        r = DoUpdateIssueStep().run(state, [])
    edit_cmd = mr.call_args_list[0][0][0]
    assert "--state" in edit_cmd
    assert "closed" in edit_cmd
    assert "--state-reason" in edit_cmd
    assert "not_planned" in edit_cmd
    assert r.outcome == "success"
    assert r.data["state"] == "closed"


def test_update_issue_combined_labels_and_state():
    state = {
        "update_issue_project": "example/project",
        "update_issue_ticket_id": 5,
        "update_issue_labels_add": ["completed"],
        "update_issue_labels_remove": ["in-progress"],
        "update_issue_state": "closed",
        "update_issue_state_reason": "completed",
    }
    fake_view = _fake_proc(0, stdout='{"state":"closed","labels":[{"name":"completed"}],"stateReason":"completed"}')
    with mock.patch(
        "gameplan.steps.do_update_issue.subprocess.run",
        side_effect=[_fake_proc(0), fake_view],
    ) as mr:
        r = DoUpdateIssueStep().run(state, [])
    assert r.outcome == "success"
    edit_cmd = mr.call_args_list[0][0][0]
    assert "--add-label" in edit_cmd
    assert "--remove-label" in edit_cmd
    assert "--state" in edit_cmd


def test_update_issue_gh_failure_returns_failure():
    state = {
        "update_issue_project": "o/r",
        "update_issue_ticket_id": 1,
        "update_issue_state": "closed",
    }
    with mock.patch(
        "gameplan.steps.do_update_issue.subprocess.run",
        return_value=_fake_proc(1, stderr="403 Forbidden"),
    ):
        r = DoUpdateIssueStep().run(state, [])
    assert r.outcome == "failure"
    assert "403" in r.data["error"]


def test_update_issue_invalid_ticket_id():
    state = {
        "update_issue_project": "o/r",
        "update_issue_ticket_id": "abc",
        "update_issue_labels_add": ["x"],
    }
    r = DoUpdateIssueStep().run(state, [])
    assert r.outcome == "failure"
