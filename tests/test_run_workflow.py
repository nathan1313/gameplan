"""Tests for do_run_workflow step.

We mock time.sleep (so polling is fast) and subprocess.run
(to fake gh calls). The real gh CLI is not invoked.
"""

from __future__ import annotations

import json
import time
from unittest import mock

import pytest

import gameplan.steps.do_run_workflow as mod
from gameplan.steps.do_run_workflow import DoRunWorkflowStep


@pytest.fixture(autouse=True)
def _stub_gh_token(monkeypatch):
    monkeypatch.setattr(mod, "gh_auth_token", lambda: "fake-test-token")
    yield


@pytest.fixture
def fast_sleep(monkeypatch):
    """Replace time.sleep with a no-op so polling tests run instantly."""
    monkeypatch.setattr(mod.time, "sleep", lambda *a, **kw: None)
    yield


def _fake_proc(returncode: int, stdout: str = "", stderr: str = ""):
    p = mock.Mock()
    p.returncode = returncode
    p.stdout = stdout
    p.stderr = stderr
    return p


def _ok_run(view_return: list | dict, view_conclusion: dict | None = None):
    """Return a function that fakes subprocess.run for both
    workflow run, run list, and run view calls in sequence."""
    state = {"calls": 0}

    def fake_run(cmd, **kw):
        state["calls"] += 1
        c = cmd
        if c[1] == "workflow" and c[2] == "run":
            return _fake_proc(0, stdout="")
        if c[1] == "run" and c[2] == "list":
            return _fake_proc(0, stdout=json.dumps(view_return if isinstance(view_return, list) else [view_return]))
        if c[1] == "run" and c[2] == "view":
            payload = view_conclusion or {"status": "completed", "conclusion": "success", "url": "https://gh/run/1", "displayTitle": "CI"}
            return _fake_proc(0, stdout=json.dumps(payload))
        # api fallback
        return _fake_proc(0, stdout="")
    return fake_run


# ---------- validation ----------


def test_missing_project_returns_failure():
    state = {"run_workflow_name": "ci.yml"}
    r = DoRunWorkflowStep().run(state, [])
    assert r.outcome == "failure"
    assert "run_workflow_project" in r.data["error"]


def test_invalid_project_format_returns_failure():
    state = {"run_workflow_project": "noslash", "run_workflow_name": "ci.yml"}
    r = DoRunWorkflowStep().run(state, [])
    assert r.outcome == "failure"
    assert "owner/repo" in r.data["error"]


def test_missing_workflow_name_returns_failure():
    state = {"run_workflow_project": "o/r"}
    r = DoRunWorkflowStep().run(state, [])
    assert r.outcome == "failure"
    assert "run_workflow_name" in r.data["error"]


def test_non_str_ref_returns_failure():
    state = {
        "run_workflow_project": "o/r",
        "run_workflow_name": "ci.yml",
        "run_workflow_ref": 123,  # not str
    }
    r = DoRunWorkflowStep().run(state, [])
    assert r.outcome == "failure"
    assert "ref" in r.data["error"]


def test_non_dict_inputs_returns_failure():
    state = {
        "run_workflow_project": "o/r",
        "run_workflow_name": "ci.yml",
        "run_workflow_inputs": "not-a-dict",
    }
    r = DoRunWorkflowStep().run(state, [])
    assert r.outcome == "failure"
    assert "inputs" in r.data["error"]


def test_non_bool_wait_returns_failure():
    state = {
        "run_workflow_project": "o/r",
        "run_workflow_name": "ci.yml",
        "run_workflow_wait": "yes",
    }
    r = DoRunWorkflowStep().run(state, [])
    assert r.outcome == "failure"
    assert "wait" in r.data["error"]


# ---------- trigger + fire-and-forget ----------


def test_fire_and_forget_skips_polling(fast_sleep):
    state = {
        "run_workflow_project": "nathan1313/gameplan",
        "run_workflow_name": "ci.yml",
        "run_workflow_ref": "feat/foo",
        "run_workflow_wait": False,
    }
    fake_run_data = {"databaseId": 999, "url": "https://gh/run/999"}
    with mock.patch.object(mod.subprocess, "run", side_effect=_ok_run(fake_run_data)):
        r = DoRunWorkflowStep().run(state, [])
    assert r.outcome == "success"
    assert r.data["workflow_run_id"] == 999
    assert r.data["workflow_run_url"] == "https://gh/run/999"
    assert r.data["status"] == "triggered"


# ---------- wait + completion ----------


def test_successful_workflow_returns_success(fast_sleep):
    state = {
        "run_workflow_project": "nathan1313/gameplan",
        "run_workflow_name": "ci.yml",
    }
    fake_run_data = {"databaseId": 100, "url": "https://gh/run/100"}
    view = {"status": "completed", "conclusion": "success", "url": "https://gh/run/100", "displayTitle": "CI"}
    with mock.patch.object(mod.subprocess, "run", side_effect=_ok_run(fake_run_data, view)):
        r = DoRunWorkflowStep().run(state, [])
    assert r.outcome == "success"
    assert r.data["workflow_conclusion"] == "success"
    assert r.data["workflow_run_id"] == 100


def test_failed_workflow_returns_failure(fast_sleep):
    state = {
        "run_workflow_project": "nathan1313/gameplan",
        "run_workflow_name": "ci.yml",
    }
    fake_run_data = {"databaseId": 101, "url": "https://gh/run/101"}
    view = {"status": "completed", "conclusion": "failure", "url": "https://gh/run/101", "displayTitle": "CI"}
    with mock.patch.object(mod.subprocess, "run", side_effect=_ok_run(fake_run_data, view)):
        r = DoRunWorkflowStep().run(state, [])
    assert r.outcome == "failure"
    assert r.data["workflow_conclusion"] == "failure"
    assert "error" in r.data


def test_cancelled_workflow_returns_needs_human(fast_sleep):
    state = {
        "run_workflow_project": "nathan1313/gameplan",
        "run_workflow_name": "ci.yml",
    }
    fake_run_data = {"databaseId": 102}
    view = {"status": "completed", "conclusion": "cancelled", "url": "x", "displayTitle": "CI"}
    with mock.patch.object(mod.subprocess, "run", side_effect=_ok_run(fake_run_data, view)):
        r = DoRunWorkflowStep().run(state, [])
    assert r.outcome == "needs_human"
    assert r.data["reason"] == "cancelled"


def test_action_required_returns_needs_human(fast_sleep):
    state = {
        "run_workflow_project": "nathan1313/gameplan",
        "run_workflow_name": "ci.yml",
    }
    fake_run_data = {"databaseId": 103}
    view = {"status": "completed", "conclusion": "action_required", "url": "x", "displayTitle": "CI"}
    with mock.patch.object(mod.subprocess, "run", side_effect=_ok_run(fake_run_data, view)):
        r = DoRunWorkflowStep().run(state, [])
    assert r.outcome == "needs_human"


def test_timed_out_conclusion_returns_infra_failure(fast_sleep):
    state = {
        "run_workflow_project": "nathan1313/gameplan",
        "run_workflow_name": "ci.yml",
    }
    fake_run_data = {"databaseId": 104}
    view = {"status": "completed", "conclusion": "timed_out", "url": "x", "displayTitle": "CI"}
    with mock.patch.object(mod.subprocess, "run", side_effect=_ok_run(fake_run_data, view)):
        r = DoRunWorkflowStep().run(state, [])
    assert r.outcome == "infra_failure"


# ---------- timeout ----------


def test_poll_timeout_returns_infra_failure(monkeypatch):
    """If the workflow never reaches 'completed' status, the step returns
    infra_failure with the configured timeout."""
    state = {
        "run_workflow_project": "nathan1313/gameplan",
        "run_workflow_name": "ci.yml",
        "run_workflow_timeout_seconds": 1,
        "run_workflow_poll_interval": 1,
    }
    # Mock time.monotonic to simulate instant timeout
    fake_run_data = {"databaseId": 105}

    # First call: monotonic returns a far future time so deadline is already past
    monotonic_calls = [0]
    def fake_monotonic():
        monotonic_calls[0] += 1
        return monotonic_calls[0] * 100  # each call returns much later

    view_in_progress = {"status": "in_progress", "conclusion": None, "url": "x", "displayTitle": "CI"}

    with mock.patch.object(mod.subprocess, "run", side_effect=_ok_run(fake_run_data, view_in_progress)), \
         mock.patch.object(mod.time, "monotonic", side_effect=fake_monotonic):
        r = DoRunWorkflowStep().run(state, [])
    assert r.outcome == "infra_failure"
    assert "did not complete within" in r.data["error"]


# ---------- trigger failure ----------


def test_gh_workflow_run_failure_returns_failure():
    state = {
        "run_workflow_project": "nathan1313/gameplan",
        "run_workflow_name": "missing.yml",
    }
    def fake_run(cmd, **kw):
        if cmd[1] == "workflow" and cmd[2] == "run":
            return _fake_proc(1, stderr="workflow not found")
        return _fake_proc(0, stdout="[]")
    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run):
        r = DoRunWorkflowStep().run(state, [])
    assert r.outcome == "failure"
    assert "workflow not found" in r.data["error"]


def test_run_not_found_returns_failure(fast_sleep):
    """If we can't find the run after triggering, fail."""
    state = {
        "run_workflow_project": "nathan1313/gameplan",
        "run_workflow_name": "ci.yml",
    }
    def fake_run(cmd, **kw):
        if cmd[1] == "workflow" and cmd[2] == "run":
            return _fake_proc(0, stdout="")
        if cmd[1] == "run" and cmd[2] == "list":
            return _fake_proc(0, stdout="[]")  # nothing found
        return _fake_proc(0, stdout="null")
    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run):
        r = DoRunWorkflowStep().run(state, [])
    assert r.outcome == "failure"
    assert "could not locate" in r.data["error"]


# ---------- inputs ----------


def test_inputs_passed_to_gh(fast_sleep):
    state = {
        "run_workflow_project": "nathan1313/gameplan",
        "run_workflow_name": "release.yml",
        "run_workflow_inputs": {"version": "1.2.3", "channel": "stable"},
        "run_workflow_wait": False,
    }
    fake_run_data = {"databaseId": 200}
    cmd_capture = []
    def fake_run(cmd, **kw):
        cmd_capture.append(cmd)
        if cmd[1] == "workflow" and cmd[2] == "run":
            return _fake_proc(0, stdout="")
        if cmd[1] == "run" and cmd[2] == "list":
            return _fake_proc(0, stdout=json.dumps([fake_run_data]))
        return _fake_proc(0, stdout="[]")
    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run):
        DoRunWorkflowStep().run(state, [])
    # First call is the trigger; check inputs are there
    trigger = cmd_capture[0]
    assert "-f" in trigger
    assert "version=1.2.3" in trigger
    assert "channel=stable" in trigger


def test_default_ref_is_main(fast_sleep):
    state = {
        "run_workflow_project": "nathan1313/gameplan",
        "run_workflow_name": "ci.yml",
        "run_workflow_wait": False,
    }
    fake_run_data = {"databaseId": 201}
    cmd_capture = []
    def fake_run(cmd, **kw):
        cmd_capture.append(cmd)
        if cmd[1] == "run" and cmd[2] == "list":
            return _fake_proc(0, stdout=json.dumps([fake_run_data]))
        return _fake_proc(0, stdout="")
    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run):
        DoRunWorkflowStep().run(state, [])
    assert "main" in cmd_capture[0]
    assert cmd_capture[0][cmd_capture[0].index("--ref") + 1] == "main"


# ---------- elapsed ----------


def test_workflow_elapsed_seconds_recorded(fast_sleep):
    state = {
        "run_workflow_project": "nathan1313/gameplan",
        "run_workflow_name": "ci.yml",
    }
    fake_run_data = {"databaseId": 202}
    view = {"status": "completed", "conclusion": "success", "url": "x", "displayTitle": "x"}
    with mock.patch.object(mod.subprocess, "run", side_effect=_ok_run(fake_run_data, view)):
        r = DoRunWorkflowStep().run(state, [])
    assert "workflow_elapsed_seconds" in r.data
    assert r.data["workflow_elapsed_seconds"] >= 0
