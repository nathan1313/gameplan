"""Tests for do_wait_for_human step.

Mocks subprocess.run (gh) and time.sleep (so polling is fast).
Validates:
- Validation: project format, ticket_id type, question required
- Posting the question formats options as numbered list
- Reply matching by option number ("1")
- Reply matching by option text (case-insensitive)
- Author filter (only expected_author counts)
- Timeout returns needs_human
- Polling resumes on no comments
- Unparseable comments are skipped
"""

from __future__ import annotations

import json
from unittest import mock

import pytest

import gameplan.steps.do_wait_for_human as mod
from gameplan.steps.do_wait_for_human import DoWaitForHumanStep


@pytest.fixture(autouse=True)
def _stub_gh_token(monkeypatch):
    monkeypatch.setattr(mod, "gh_auth_token", lambda: "fake-test-token")
    yield


@pytest.fixture
def fast_sleep(monkeypatch):
    """Replace time.sleep with no-op so polling finishes instantly."""
    monkeypatch.setattr(mod.time, "sleep", lambda *a, **kw: None)
    yield


def _fake_proc(returncode: int, stdout: str = "", stderr: str = ""):
    p = mock.Mock()
    p.returncode = returncode
    p.stdout = stdout
    p.stderr = stderr
    return p


# ---------- validation ----------


def test_missing_project_returns_failure():
    r = DoWaitForHumanStep().run({"wait_for_human_ticket_id": 1, "wait_for_human_question": "?"}, [])
    assert r.outcome == "failure"
    assert "wait_for_human_project" in r.data["error"]


def test_invalid_project_returns_failure():
    r = DoWaitForHumanStep().run(
        {"wait_for_human_project": "noslash", "wait_for_human_ticket_id": 1, "wait_for_human_question": "?"}, []
    )
    assert r.outcome == "failure"
    assert "owner/repo" in r.data["error"]


def test_missing_ticket_id_returns_failure():
    r = DoWaitForHumanStep().run(
        {"wait_for_human_project": "o/r", "wait_for_human_question": "?"}, []
    )
    assert r.outcome == "failure"
    assert "ticket_id" in r.data["error"]


def test_non_int_ticket_id_returns_failure():
    r = DoWaitForHumanStep().run(
        {"wait_for_human_project": "o/r", "wait_for_human_ticket_id": "x", "wait_for_human_question": "?"}, []
    )
    assert r.outcome == "failure"
    assert "must be int" in r.data["error"]


def test_missing_question_returns_failure():
    r = DoWaitForHumanStep().run(
        {"wait_for_human_project": "o/r", "wait_for_human_ticket_id": 1}, []
    )
    assert r.outcome == "failure"
    assert "question" in r.data["error"]


def test_non_str_question_returns_failure():
    r = DoWaitForHumanStep().run(
        {"wait_for_human_project": "o/r", "wait_for_human_ticket_id": 1, "wait_for_human_question": 42}, []
    )
    assert r.outcome == "failure"
    assert "must be str" in r.data["error"]


def test_non_list_options_returns_failure():
    r = DoWaitForHumanStep().run(
        {"wait_for_human_project": "o/r", "wait_for_human_ticket_id": 1,
         "wait_for_human_question": "?", "wait_for_human_options": "x"}, []
    )
    assert r.outcome == "failure"


def test_non_str_options_entry_returns_failure():
    r = DoWaitForHumanStep().run(
        {"wait_for_human_project": "o/r", "wait_for_human_ticket_id": 1,
         "wait_for_human_question": "?", "wait_for_human_options": ["ok", 99]}, []
    )
    assert r.outcome == "failure"


# ---------- question posting ----------


def test_post_question_calls_gh_with_args(fast_sleep):
    """First gh call posts the question; verify the command."""
    state = {
        "wait_for_human_project": "example/project",
        "wait_for_human_ticket_id": 42,
        "wait_for_human_question": "Ship it?",
        "wait_for_human_options": ["yes", "no"],
        "wait_for_human_timeout_seconds": 1,
        "wait_for_human_poll_interval": 1,
    }

    # Override monotonic so we time out immediately after posting
    counter = [0]
    def fake_monotonic():
        counter[0] += 1000
        return counter[0]

    calls = []
    def fake_run(cmd, **kw):
        calls.append(cmd)
        if cmd[1] == "issue" and cmd[2] == "comment":
            return _fake_proc(0, stdout="https://github.com/example/project/issues/42#issuecomment-999")
        # api call for comments - return empty
        return _fake_proc(0, stdout="")

    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run), \
         mock.patch.object(mod.time, "monotonic", side_effect=fake_monotonic):
        r = DoWaitForHumanStep().run(state, [])

    # First call: post question with formatted body
    assert calls[0][:4] == ["gh", "issue", "comment", "42"]
    assert "--body" in calls[0]
    body_idx = calls[0].index("--body") + 1
    body = calls[0][body_idx]
    assert "Ship it?" in body
    assert "1. yes" in body
    assert "2. no" in body
    assert r.outcome == "needs_human"  # timed out


def test_question_post_failure_returns_failure(fast_sleep):
    state = {
        "wait_for_human_project": "o/r",
        "wait_for_human_ticket_id": 1,
        "wait_for_human_question": "?",
    }

    def fake_run(cmd, **kw):
        return _fake_proc(1, stderr="gh: 403 Forbidden")
    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run), \
         mock.patch.object(mod.time, "monotonic", side_effect=lambda c=[0]: (c.__setitem__(0, c[0] + 1) or c[0])):
        r = DoWaitForHumanStep().run(state, [])
    assert r.outcome == "failure"
    assert "could not post question" in r.data["error"]


# ---------- reply matching ----------


def test_match_by_number(fast_sleep):
    state = {
        "wait_for_human_project": "o/r",
        "wait_for_human_ticket_id": 1,
        "wait_for_human_question": "Pick:",
        "wait_for_human_options": ["yes", "no"],
        "wait_for_human_timeout_seconds": 60,
        "wait_for_human_poll_interval": 1,
    }
    posted = []
    def fake_run(cmd, **kw):
        if cmd[1] == "issue" and cmd[2] == "comment":
            posted.append(cmd)
            return _fake_proc(0, stdout="https://gh/x")
        # fetch comments — return one reply "1"
        return _fake_proc(0, stdout=json.dumps({"id": 1, "body": "1", "author": "alice", "created_at": "2099-01-01T00:00:01Z"}))

    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run), \
         mock.patch.object(mod.time, "monotonic", side_effect=lambda c=[0]: (c.__setitem__(0, c[0] + 1) or c[0])):
        r = DoWaitForHumanStep().run(state, [])

    assert r.outcome == "success"
    assert r.data["matched_option"] == "yes"
    assert r.data["matched_author"] == "alice"


def test_match_by_text_case_insensitive(fast_sleep):
    state = {
        "wait_for_human_project": "o/r",
        "wait_for_human_ticket_id": 1,
        "wait_for_human_question": "Pick:",
        "wait_for_human_options": ["Yes ship it", "No revert"],
        "wait_for_human_timeout_seconds": 60,
        "wait_for_human_poll_interval": 1,
    }
    def fake_run(cmd, **kw):
        if cmd[1] == "issue" and cmd[2] == "comment":
            return _fake_proc(0, stdout="https://gh/x")
        return _fake_proc(0, stdout=json.dumps({"id": 1, "body": "YES SHIP IT please", "author": "alice", "created_at": "2099-01-01T00:00:01Z"}))

    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run), \
         mock.patch.object(mod.time, "monotonic", side_effect=lambda c=[0]: (c.__setitem__(0, c[0] + 1) or c[0])):
        r = DoWaitForHumanStep().run(state, [])

    assert r.outcome == "success"
    assert r.data["matched_option"] == "Yes ship it"


def test_no_options_returns_full_body_as_match(fast_sleep):
    state = {
        "wait_for_human_project": "o/r",
        "wait_for_human_ticket_id": 1,
        "wait_for_human_question": "What's the ETA?",
        "wait_for_human_timeout_seconds": 60,
        "wait_for_human_poll_interval": 1,
    }
    def fake_run(cmd, **kw):
        if cmd[1] == "issue" and cmd[2] == "comment":
            return _fake_proc(0, stdout="https://gh/x")
        return _fake_proc(0, stdout=json.dumps({"id": 1, "body": "Maybe 2 days", "author": "alice", "created_at": "2099-01-01T00:00:01Z"}))

    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run), \
         mock.patch.object(mod.time, "monotonic", side_effect=lambda c=[0]: (c.__setitem__(0, c[0] + 1) or c[0])):
        r = DoWaitForHumanStep().run(state, [])

    assert r.outcome == "success"
    assert r.data["matched_body"] == "Maybe 2 days"
    assert r.data["matched_option"] is None  # no options set


def test_author_filter_ignores_other_authors(fast_sleep):
    """When expected_author is set, only that author's replies count."""
    state = {
        "wait_for_human_project": "o/r",
        "wait_for_human_ticket_id": 1,
        "wait_for_human_question": "OK?",
        "wait_for_human_expected_author": "alice",
        "wait_for_human_timeout_seconds": 1,
        "wait_for_human_poll_interval": 1,
    }
    def fake_run(cmd, **kw):
        if cmd[1] == "issue" and cmd[2] == "comment":
            return _fake_proc(0, stdout="https://gh/x")
        # bob comments (wrong author)
        return _fake_proc(0, stdout=json.dumps({"id": 1, "body": "OK", "author": "bob", "created_at": "2099-01-01T00:00:01Z"}))

    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run), \
         mock.patch.object(mod.time, "monotonic", side_effect=lambda c=[0]: (c.__setitem__(0, c[0] + 1) or c[0])):
        r = DoWaitForHumanStep().run(state, [])

    # bob's reply was ignored, timeout fired → needs_human
    assert r.outcome == "needs_human"
    assert "no_reply_within_timeout" in r.data["reason"]


def test_expected_author_can_be_authorized_user(fast_sleep):
    state = {
        "wait_for_human_project": "o/r",
        "wait_for_human_ticket_id": 1,
        "wait_for_human_question": "OK?",
        "wait_for_human_expected_author": "alice",
        "wait_for_human_timeout_seconds": 60,
        "wait_for_human_poll_interval": 1,
    }
    def fake_run(cmd, **kw):
        if cmd[1] == "issue" and cmd[2] == "comment":
            return _fake_proc(0, stdout="https://gh/x")
        return _fake_proc(0, stdout=json.dumps({"id": 1, "body": "OK", "author": "alice", "created_at": "2099-01-01T00:00:01Z"}))

    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run), \
         mock.patch.object(mod.time, "monotonic", side_effect=lambda c=[0]: (c.__setitem__(0, c[0] + 1) or c[0])):
        r = DoWaitForHumanStep().run(state, [])
    assert r.outcome == "success"
    assert r.data["matched_author"] == "alice"


# ---------- timeout ----------


def test_timeout_returns_needs_human(fast_sleep):
    state = {
        "wait_for_human_project": "o/r",
        "wait_for_human_ticket_id": 1,
        "wait_for_human_question": "?",
        "wait_for_human_timeout_seconds": 1,
        "wait_for_human_poll_interval": 1,
    }
    def fake_run(cmd, **kw):
        if cmd[1] == "issue" and cmd[2] == "comment":
            return _fake_proc(0, stdout="https://gh/x")
        return _fake_proc(0, stdout="")  # no comments

    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run), \
         mock.patch.object(mod.time, "monotonic", side_effect=lambda c=[0]: (c.__setitem__(0, c[0] + 1) or c[0])):
        r = DoWaitForHumanStep().run(state, [])
    assert r.outcome == "needs_human"
    assert "no_reply_within_timeout" in r.data["reason"]
    assert "question_url" in r.data


# ---------- unparseable ----------


def test_unparseable_comment_line_skipped(fast_sleep):
    """NDJSON parser skips lines that aren't valid JSON."""
    state = {
        "wait_for_human_project": "o/r",
        "wait_for_human_ticket_id": 1,
        "wait_for_human_question": "?",
        "wait_for_human_timeout_seconds": 60,
        "wait_for_human_poll_interval": 1,
    }
    counter = [0]
    def side_effect(cmd, **kw):
        counter[0] += 1
        if cmd[1] == "issue" and cmd[2] == "comment":
            return _fake_proc(0, stdout="https://gh/x")
        if counter[0] <= 2:
            return _fake_proc(0, stdout="garbage\nnot-json")
        return _fake_proc(0, stdout=json.dumps({"id": 1, "body": "OK", "author": "alice", "created_at": "2099-01-01T00:00:01Z"}))

    with mock.patch.object(mod.subprocess, "run", side_effect=side_effect), \
         mock.patch.object(mod.time, "monotonic", side_effect=lambda c=[0]: (c.__setitem__(0, c[0] + 1) or c[0])):
        r = DoWaitForHumanStep().run(state, [])
    # Eventually found a valid reply
    assert r.outcome == "success"


def test_empty_comment_body_ignored(fast_sleep):
    state = {
        "wait_for_human_project": "o/r",
        "wait_for_human_ticket_id": 1,
        "wait_for_human_question": "?",
        "wait_for_human_timeout_seconds": 60,
        "wait_for_human_poll_interval": 1,
    }
    counter = [0]
    def side_effect(cmd, **kw):
        counter[0] += 1
        if cmd[1] == "issue" and cmd[2] == "comment":
            return _fake_proc(0, stdout="https://gh/x")
        if counter[0] == 2:
            return _fake_proc(0, stdout=json.dumps({"id": 1, "body": "", "author": "alice", "created_at": "2099-01-01T00:00:01Z"}))
        if counter[0] == 3:
            return _fake_proc(0, stdout=json.dumps({"id": 2, "body": "actual reply", "author": "alice", "created_at": "2099-01-01T00:00:01Z"}))
        return _fake_proc(0, stdout="")

    with mock.patch.object(mod.subprocess, "run", side_effect=side_effect), \
         mock.patch.object(mod.time, "monotonic", side_effect=lambda c=[0]: (c.__setitem__(0, c[0] + 1) or c[0])):
        r = DoWaitForHumanStep().run(state, [])
    assert r.outcome == "success"
    assert r.data["matched_body"] == "actual reply"


def test_first_reply_wins_when_multiple(fast_sleep):
    """If multiple matching replies exist, the first one wins."""
    state = {
        "wait_for_human_project": "o/r",
        "wait_for_human_ticket_id": 1,
        "wait_for_human_question": "?",
        "wait_for_human_options": ["yes", "no"],
        "wait_for_human_timeout_seconds": 60,
        "wait_for_human_poll_interval": 1,
    }
    counter = [0]
    def side_effect(cmd, **kw):
        counter[0] += 1
        if cmd[1] == "issue" and cmd[2] == "comment":
            return _fake_proc(0, stdout="https://gh/x")
        if counter[0] == 2:
            return _fake_proc(0, stdout="\n".join([
                json.dumps({"id": 1, "body": "1", "author": "alice", "created_at": "2099-01-01T00:00:01Z"}),
                json.dumps({"id": 2, "body": "2", "author": "bob", "created_at": "2099-01-01T00:00:01Z"}),
            ]))
        return _fake_proc(0, stdout="")

    with mock.patch.object(mod.subprocess, "run", side_effect=side_effect), \
         mock.patch.object(mod.time, "monotonic", side_effect=lambda c=[0]: (c.__setitem__(0, c[0] + 1) or c[0])):
        r = DoWaitForHumanStep().run(state, [])
    assert r.outcome == "success"
    assert r.data["matched_option"] == "yes"  # alice's "1"
    assert r.data["matched_author"] == "alice"
