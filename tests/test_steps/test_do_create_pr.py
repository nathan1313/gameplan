"""Tests for the do_create_pr step."""

from __future__ import annotations

import gameplan.steps  # noqa: F401  -- registers all steps via decorators
from gameplan.step import instantiate_step


def test_do_create_pr_step_instantiable():
    step = instantiate_step("do_create_pr")
    assert step.name == "do_create_pr"


# Integration test for OpenSpec change `wired-do-create-pr`.
# Mocks gh_ops.push_branch and gh_ops.create_pr so no real gh
# network call is made. Validates that the pr_url flows through
# and that the empty-diff guard short-circuits before gh is called.

_PULL_URL = "https://github.com/example/project/pull/123"


def _make_state(tmp_path, *, branch="iacp/autofix-99", is_on_main=False, has_worktree=True):
    state = {
        "project": "example/project",
        "ticket_id": 99,
        "title": "Fix widget state",
        "body": "Bug description here.",
        "branch": branch,
        "worktree_path": str(tmp_path) if has_worktree else None,
    }
    if is_on_main:
        state["validator_discovered_on_main"] = True
    return state


def test_do_create_pr_happy_path(tmp_path, monkeypatch):
    """Real commit on branch -> push + create PR + pr_url populated."""
    from gameplan.steps._helpers.results import CreatePrResult

    # Track call order so we can assert push happens before create_pr.
    calls = []

    def fake_push(repo_dir, branch):
        calls.append(("push", branch))
        return True

    def fake_create_pr(*, repo, branch, title, body, draft=False):
        calls.append(("create_pr", repo, branch, draft))
        return _PULL_URL

    monkeypatch.setattr("gameplan.gh_ops.push_branch", fake_push)
    monkeypatch.setattr("gameplan.gh_ops.create_pr", fake_create_pr)
    # Non-empty diff: is_empty_diff returns False.
    monkeypatch.setattr("gameplan.branch.is_empty_diff", lambda cwd, branch: False)

    step = instantiate_step("do_create_pr")
    state = _make_state(tmp_path)
    result = step.run(state=state, profiles=[])

    assert isinstance(result, CreatePrResult)
    assert result.outcome == "fixed"
    assert result.pr_url == _PULL_URL
    assert result.branch == "iacp/autofix-99"
    # Order: push first, then create_pr.
    assert len(calls) == 2
    assert calls[0][0] == "push"
    assert calls[1][0] == "create_pr"
    # Default is draft; the plan field draft_pr decides (default True).
    assert calls[1][3] is True


def test_do_create_pr_draft_flag_comes_from_state(tmp_path, monkeypatch):
    """draft_pr: false in the plan → the PR opens non-draft."""
    import gameplan.gh_ops as gh_ops
    import gameplan.branch as branch_mod
    from gameplan.steps.do_create_pr import DoCreatePrStep

    calls = []
    monkeypatch.setattr(branch_mod, "is_empty_diff", lambda *a: False)
    monkeypatch.setattr(gh_ops, "push_branch", lambda *a: True)

    def fake_create_pr(*, repo, branch, title, body, draft=False):
        calls.append(draft)
        return "https://github.com/o/r/pull/7"

    monkeypatch.setattr(gh_ops, "create_pr", fake_create_pr)
    state = {
        "branch": "iacp/autofix-99",
        "project": "o/r",
        "ticket_id": 99,
        "title": "t",
        "body": "b",
        "worktree_path": str(tmp_path),
        "draft_pr": False,
    }
    DoCreatePrStep().run(state, [])
    assert calls == [False]


def test_do_create_pr_empty_diff_refuses(tmp_path, monkeypatch):
    """Empty diff -> outcome=skipped, gh_ops never called."""
    from gameplan.steps._helpers.results import CreatePrResult

    push_called = []
    create_called = []

    monkeypatch.setattr("gameplan.gh_ops.push_branch", lambda *a, **k: push_called.append(True) or True)
    monkeypatch.setattr("gameplan.gh_ops.create_pr", lambda *a, **k: create_called.append(True) or _PULL_URL)
    # Empty diff.
    monkeypatch.setattr("gameplan.branch.is_empty_diff", lambda cwd, branch: True)

    step = instantiate_step("do_create_pr")
    state = _make_state(tmp_path)
    result = step.run(state=state, profiles=[])

    assert isinstance(result, CreatePrResult)
    assert result.outcome == "skipped"
    assert "empty diff" in result.summary
    assert result.pr_url == ""
    # The empty-diff guard MUST short-circuit before any gh call.
    assert push_called == []
    assert create_called == []


def test_do_create_pr_is_on_main_short_circuits(tmp_path, monkeypatch):
    """validator_discovered_on_main=True -> outcome=fixed, no gh call."""
    from gameplan.steps._helpers.results import CreatePrResult

    push_called = []
    create_called = []
    monkeypatch.setattr("gameplan.gh_ops.push_branch", lambda *a, **k: push_called.append(True) or True)
    monkeypatch.setattr("gameplan.gh_ops.create_pr", lambda *a, **k: create_called.append(True) or _PULL_URL)

    step = instantiate_step("do_create_pr")
    state = _make_state(tmp_path, is_on_main=True)
    result = step.run(state=state, profiles=[])

    assert isinstance(result, CreatePrResult)
    assert result.outcome == "fixed"
    assert "on-main" in result.summary
    # No PR URL — we already merged on main.
    assert result.pr_url == ""
    # No gh call at all.
    assert push_called == []
    assert create_called == []


def test_do_create_pr_missing_branch_fails(tmp_path, monkeypatch):
    """No branch in state -> outcome=failed."""
    from gameplan.steps._helpers.results import CreatePrResult

    step = instantiate_step("do_create_pr")
    state = _make_state(tmp_path, branch="")
    result = step.run(state=state, profiles=[])
    assert isinstance(result, CreatePrResult)
    assert result.outcome == "failed"
    assert "branch" in result.summary


def test_do_create_pr_push_failure_fails(tmp_path, monkeypatch):
    """git push returns False -> outcome=failed (no create_pr call)."""
    from gameplan.steps._helpers.results import CreatePrResult

    create_called = []
    monkeypatch.setattr("gameplan.gh_ops.push_branch", lambda *a, **k: False)
    monkeypatch.setattr("gameplan.gh_ops.create_pr", lambda *a, **k: create_called.append(True) or _PULL_URL)
    monkeypatch.setattr("gameplan.branch.is_empty_diff", lambda cwd, branch: False)

    step = instantiate_step("do_create_pr")
    state = _make_state(tmp_path)
    result = step.run(state=state, profiles=[])

    assert isinstance(result, CreatePrResult)
    assert result.outcome == "failed"
    assert "push" in result.summary.lower()
    assert create_called == []
