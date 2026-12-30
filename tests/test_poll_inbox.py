"""Tests for do_poll_inbox step.

Mocks subprocess.run (gh) and the filesystem. Validates:
- Disjoint include/exclude label validation
- Initial poll with no state file uses lookback window
- Subsequent polls skip already-seen issues (delta)
- State file persists across calls (atomic write via rename)
- gh failure surfaces in error data
- Corrupt state file is treated as fresh start
- Filters compose (label_include + state + since)
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from unittest import mock

import pytest

import gameplan.steps.do_poll_inbox as mod
from gameplan.steps.do_poll_inbox import DoPollInboxStep


@pytest.fixture(autouse=True)
def _stub_gh_token(monkeypatch):
    monkeypatch.setattr(mod, "gh_auth_token", lambda: "fake-test-token")
    yield


@pytest.fixture
def tmp_state_dir(tmp_path: Path, monkeypatch):
    """Redirect the default state directory to tmp_path."""
    state_dir = tmp_path / "inbox_state"
    monkeypatch.setattr(mod, "_DEFAULT_STATE_DIR", str(state_dir))
    return state_dir


def _fake_proc(returncode: int, stdout: str = "", stderr: str = ""):
    p = mock.Mock()
    p.returncode = returncode
    p.stdout = stdout
    p.stderr = stderr
    return p


# ---------- validation ----------


def test_missing_project_returns_failure():
    r = DoPollInboxStep().run({}, [])
    assert r.outcome == "failure"
    assert "poll_inbox_project" in r.data["error"]


def test_invalid_project_format_returns_failure():
    r = DoPollInboxStep().run({"poll_inbox_project": "noslash"}, [])
    assert r.outcome == "failure"
    assert "owner/repo" in r.data["error"]


def test_non_list_label_include_returns_failure():
    r = DoPollInboxStep().run(
        {"poll_inbox_project": "o/r", "poll_inbox_label_include": "bug"}, []
    )
    assert r.outcome == "failure"
    assert "label_include" in r.data["error"]


def test_non_list_label_exclude_returns_failure():
    r = DoPollInboxStep().run(
        {"poll_inbox_project": "o/r", "poll_inbox_label_exclude": "bug"}, []
    )
    assert r.outcome == "failure"
    assert "label_exclude" in r.data["error"]


def test_disjoint_include_exclude_returns_failure():
    r = DoPollInboxStep().run(
        {
            "poll_inbox_project": "o/r",
            "poll_inbox_label_include": ["bug"],
            "poll_inbox_label_exclude": ["bug"],
        }, []
    )
    assert r.outcome == "failure"
    assert "disjoint" in r.data["error"]


def test_invalid_state_returns_failure():
    r = DoPollInboxStep().run(
        {"poll_inbox_project": "o/r", "poll_inbox_state": "weird"}, []
    )
    assert r.outcome == "failure"
    assert "poll_inbox_state" in r.data["error"]


def test_non_int_limit_returns_failure():
    r = DoPollInboxStep().run(
        {"poll_inbox_project": "o/r", "poll_inbox_limit": "many"}, []
    )
    assert r.outcome == "failure"
    assert "limit" in r.data["error"]


# ---------- first poll (no state file) ----------


def test_first_poll_returns_all_issues_as_new(tmp_state_dir):
    fake_issues = json.dumps([
        {"number": 1, "title": "Bug A", "labels": [{"name": "bug"}], "state": "OPEN", "url": "x"},
        {"number": 2, "title": "Bug B", "labels": [], "state": "OPEN", "url": "y"},
    ])
    with mock.patch.object(mod.subprocess, "run", return_value=_fake_proc(0, stdout=fake_issues)):
        r = DoPollInboxStep().run(
            {"poll_inbox_project": "o/r"}, []
        )
    assert r.outcome == "success"
    assert r.data["poll_inbox_seen_count"] == 0
    assert r.data["poll_inbox_total_count"] == 2
    assert len(r.data["poll_inbox_new_issues"]) == 2
    assert r.data["new_issue_numbers"] == [1, 2]


def test_first_poll_uses_lookback_window(tmp_state_dir):
    """Without a state file or since filter, use N-day lookback."""
    fake_issues = "[]"
    captured_cmd = []
    def fake_run(cmd, **kw):
        captured_cmd.append(cmd)
        return _fake_proc(0, stdout=fake_issues)
    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run):
        DoPollInboxStep().run(
            {"poll_inbox_project": "o/r"}, []
        )
    cmd = captured_cmd[0]
    # Should have a --search with created:>YYYY-MM-DD
    search_args = [c for c in cmd if c.startswith("created:>")]
    assert len(search_args) == 1


def test_explicit_since_overrides_lookback(tmp_state_dir):
    fake_issues = "[]"
    captured_cmd = []
    def fake_run(cmd, **kw):
        captured_cmd.append(cmd)
        return _fake_proc(0, stdout=fake_issues)
    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run):
        DoPollInboxStep().run(
            {"poll_inbox_project": "o/r", "poll_inbox_since": "2025-01-01"}, []
        )
    cmd = captured_cmd[0]
    search_args = [c for c in cmd if c.startswith("created:>")]
    assert search_args == ["created:>2025-01-01"]


# ---------- delta tracking ----------


def test_second_poll_returns_only_new_issues(tmp_state_dir):
    """Issues seen in the first poll should not appear in the second."""
    initial = json.dumps([
        {"number": 1, "title": "Bug A", "labels": [], "state": "OPEN"},
        {"number": 2, "title": "Bug B", "labels": [], "state": "OPEN"},
    ])
    second = json.dumps([
        {"number": 1, "title": "Bug A", "labels": [], "state": "OPEN"},  # already seen
        {"number": 2, "title": "Bug B", "labels": [], "state": "OPEN"},  # already seen
        {"number": 3, "title": "Bug C", "labels": [], "state": "OPEN"},  # new
    ])

    responses = [_fake_proc(0, stdout=initial), _fake_proc(0, stdout=second)]
    with mock.patch.object(mod.subprocess, "run", side_effect=responses):
        # First poll: should see 2 new
        r1 = DoPollInboxStep().run({"poll_inbox_project": "o/r"}, [])
        assert len(r1.data["poll_inbox_new_issues"]) == 2

        # Second poll: should see 1 new (issue #3)
        r2 = DoPollInboxStep().run({"poll_inbox_project": "o/r"}, [])
        assert len(r2.data["poll_inbox_new_issues"]) == 1
        assert r2.data["new_issue_numbers"] == [3]


def test_state_file_persists_across_polls(tmp_state_dir):
    initial = json.dumps([{"number": 5, "title": "x", "labels": [], "state": "OPEN"}])
    with mock.patch.object(mod.subprocess, "run", return_value=_fake_proc(0, stdout=initial)):
        DoPollInboxStep().run({"poll_inbox_project": "o/r"}, [])
    # State file should exist
    state_file = tmp_state_dir / "o__r.json"
    assert state_file.exists()
    data = json.loads(state_file.read_text())
    assert 5 in data["seen_ids"]
    assert "last_polled_at" in data


def test_explicit_state_file_location_honored(tmp_path):
    """Operator can override the default state file location."""
    state_file = tmp_path / "custom_inbox.json"
    fake_issues = json.dumps([{"number": 7, "title": "x", "labels": [], "state": "OPEN"}])
    with mock.patch.object(mod.subprocess, "run", return_value=_fake_proc(0, stdout=fake_issues)):
        r = DoPollInboxStep().run(
            {"poll_inbox_project": "o/r", "poll_inbox_state_file": str(state_file)},
            []
        )
    assert state_file.exists()
    assert r.data["poll_inbox_state_file"] == str(state_file)


# ---------- filters ----------


def test_label_include_passed_to_gh(tmp_state_dir):
    fake_issues = "[]"
    captured_cmd = []
    def fake_run(cmd, **kw):
        captured_cmd.append(cmd)
        return _fake_proc(0, stdout=fake_issues)
    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run):
        DoPollInboxStep().run(
            {"poll_inbox_project": "o/r", "poll_inbox_label_include": ["bug", "p1"]},
            []
        )
    cmd = captured_cmd[0]
    labels = [cmd[i + 1] for i, c in enumerate(cmd) if c == "--label"]
    assert set(labels) == {"bug", "p1"}


def test_label_exclude_applied_client_side(tmp_state_dir):
    """Even if gh filters out labels, we double-check client-side."""
    fake_issues = json.dumps([
        {"number": 1, "title": "x", "labels": [{"name": "bug"}], "state": "OPEN"},
        {"number": 2, "title": "y", "labels": [{"name": "wontfix"}], "state": "OPEN"},
    ])
    with mock.patch.object(mod.subprocess, "run", return_value=_fake_proc(0, stdout=fake_issues)):
        r = DoPollInboxStep().run(
            {"poll_inbox_project": "o/r", "poll_inbox_label_exclude": ["wontfix"]},
            []
        )
    # Only issue 1 should be in new_issues
    assert r.data["new_issue_numbers"] == [1]


def test_state_filter_open_default(tmp_state_dir):
    """Default state filter is 'open'."""
    fake_issues = "[]"
    captured_cmd = []
    def fake_run(cmd, **kw):
        captured_cmd.append(cmd)
        return _fake_proc(0, stdout=fake_issues)
    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run):
        DoPollInboxStep().run({"poll_inbox_project": "o/r"}, [])
    cmd = captured_cmd[0]
    assert "--state" in cmd
    assert cmd[cmd.index("--state") + 1] == "open"


# ---------- gh failure ----------


def test_gh_failure_returns_failure_with_cmd(tmp_state_dir):
    with mock.patch.object(
        mod.subprocess, "run",
        return_value=_fake_proc(1, stderr="403 Forbidden"),
    ):
        r = DoPollInboxStep().run({"poll_inbox_project": "o/r"}, [])
    assert r.outcome == "failure"
    assert "403" in r.data["error"]
    assert "gh_cmd" in r.data


def test_malformed_gh_output_returns_failure(tmp_state_dir):
    with mock.patch.object(mod.subprocess, "run", return_value=_fake_proc(0, stdout="{not json")):
        r = DoPollInboxStep().run({"poll_inbox_project": "o/r"}, [])
    assert r.outcome == "failure"
    assert "not valid JSON" in r.data["error"]


# ---------- corrupt state file ----------


def test_corrupt_state_file_treated_as_fresh(tmp_state_dir):
    """A corrupt state file shouldn't block the poll — treat as fresh start."""
    state_file = tmp_state_dir / "o__r.json"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text("{this is not valid json")

    fake_issues = json.dumps([{"number": 99, "title": "x", "labels": [], "state": "OPEN"}])
    with mock.patch.object(mod.subprocess, "run", return_value=_fake_proc(0, stdout=fake_issues)):
        r = DoPollInboxStep().run({"poll_inbox_project": "o/r"}, [])
    assert r.outcome == "success"
    # All issues should be new since corrupt state file = empty seen set
    assert r.data["poll_inbox_seen_count"] == 0
    assert r.data["new_issue_numbers"] == [99]


# ---------- empty repo ----------


def test_empty_repo_returns_empty_new_issues(tmp_state_dir):
    with mock.patch.object(mod.subprocess, "run", return_value=_fake_proc(0, stdout="[]")):
        r = DoPollInboxStep().run({"poll_inbox_project": "o/r"}, [])
    assert r.outcome == "success"
    assert r.data["poll_inbox_new_issues"] == []
    assert r.data["poll_inbox_total_count"] == 0
