"""Tests for the fetch_issue step."""

from __future__ import annotations

import gameplan.steps  # noqa: F401  -- registers all steps via decorators
from gameplan.step import all_step_names, get_step_class, instantiate_step


def test_all_5_step_names_registered():
    """After importing gameplan.steps, all 5 names appear in registry."""
    expected = {
        "fetch_issue",
        "do_attempt_fix",
        "do_validate_fix",
        "do_run_tests",
        "do_create_pr",
    }
    actual = set(all_step_names())
    assert expected.issubset(actual), f"missing: {expected - actual}"


def test_each_step_subclass_of_step_abc():
    """All registered steps subclass gameplan.step.Step."""
    for name in ["fetch_issue", "do_attempt_fix", "do_validate_fix",
                 "do_run_tests", "do_create_pr"]:
        cls = get_step_class(name)
        from gameplan.step import Step as StepABC
        assert issubclass(cls, StepABC)
        # And has a run method
        assert hasattr(cls, "run")


def test_fetch_issue_step_instantiable():
    step = instantiate_step("fetch_issue")
    assert step.name == "fetch_issue"



def test_fetch_issue_happy_path(tmp_path, monkeypatch):
    """get_issue returns a real-shaped dict -> outcome=fetched, fields populated."""
    from gameplan.steps._helpers.results import FetchIssueResult

    fake_issue = {
        "title": "Title field doesn't accept commas",
        "body": "When I type a comma, the field rejects it.",
        "labels": [{"name": "bug"}, {"name": "ios"}],
    }
    monkeypatch.setattr(
        "gameplan.gh_ops.get_issue",
        lambda repo, issue_number: fake_issue,
    )
    step = instantiate_step("fetch_issue")
    state = {"project": "example/project", "ticket_id": 122}
    result = step.run(state=state, profiles=[])
    assert isinstance(result, FetchIssueResult)
    assert result.outcome == "fetched"
    assert result.issue_number == 122
    assert result.title == "Title field doesn't accept commas"
    assert "comma" in result.body
    assert result.labels == [{"name": "bug"}, {"name": "ios"}]  # raw label dicts
    assert result.project_repo == "example/project"


def test_fetch_issue_404_raises(monkeypatch):
    """get_issue raises (e.g. 404) -> exception propagates to the runner."""
    def raise_not_found(repo, issue_number):
        raise RuntimeError(f"404: issue {issue_number} not found in {repo}")

    monkeypatch.setattr("gameplan.gh_ops.get_issue", raise_not_found)

    step = instantiate_step("fetch_issue")
    state = {"project": "example/project", "ticket_id": 99999}
    try:
        step.run(state=state, profiles=[])
    except RuntimeError as e:
        assert "not found" in str(e)
    else:
        raise AssertionError("expected RuntimeError to propagate")


def test_fetch_issue_auth_failure_raises(monkeypatch):
    """get_issue raises on auth failure -> exception propagates."""
    def raise_auth_error(repo, issue_number):
        raise RuntimeError("401: bad credentials, gh auth status failed")

    monkeypatch.setattr("gameplan.gh_ops.get_issue", raise_auth_error)

    step = instantiate_step("fetch_issue")
    state = {"project": "example/project", "ticket_id": 122}
    try:
        step.run(state=state, profiles=[])
    except RuntimeError as e:
        assert "auth" in str(e) or "401" in str(e)
    else:
        raise AssertionError("expected RuntimeError to propagate")


def test_fetch_issue_missing_project():
    """No project in state -> outcome=failed, no gh call."""
    from gameplan.steps._helpers.results import FetchIssueResult
    from unittest.mock import patch

    step = instantiate_step("fetch_issue")
    state = {"ticket_id": 122}  # no project
    with patch("gameplan.gh_ops.get_issue") as mock_get:
        result = step.run(state=state, profiles=[])
    assert isinstance(result, FetchIssueResult)
    assert result.outcome == "failed"
    assert result.title == ""
    assert result.body == ""
    mock_get.assert_not_called()


def test_fetch_issue_missing_ticket():
    """No ticket_id in state -> outcome=failed, no gh call."""
    from gameplan.steps._helpers.results import FetchIssueResult
    from unittest.mock import patch

    step = instantiate_step("fetch_issue")
    state = {"project": "example/project"}  # no ticket_id
    with patch("gameplan.gh_ops.get_issue") as mock_get:
        result = step.run(state=state, profiles=[])
    assert isinstance(result, FetchIssueResult)
    assert result.outcome == "failed"
    mock_get.assert_not_called()
