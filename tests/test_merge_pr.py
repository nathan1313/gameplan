"""do_merge_pr tests — merge gates, model verdict, auto fallback."""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from gameplan import gh_ops
from gameplan.steps.do_merge_pr import DoMergePrStep, _checks_failing


class _Profile:
    name = "merger-m21"
    model_provider = "minimax"
    model_id = "MiniMax-M2.1"
    model_base_url = None
    system_prompt = "merge decider"
    prompt_template = ""
    budget_usd = None
    hive = None


PR_URL = "https://github.com/o/r/pull/42"
OPEN_CLEAN = {
    "state": "OPEN",
    "isDraft": False,
    "mergeable": "MERGEABLE",
    "mergeStateStatus": "CLEAN",
    "title": "fix: typo",
    "url": PR_URL,
    "statusCheckRollup": [],
}


def _state(**over: Any) -> dict[str, Any]:
    s: dict[str, Any] = {
        "pr_url": PR_URL,
        "project": "o/r",
        "worktree_path": None,
        "summary": "validator verified the fix",
    }
    s.update(over)
    return s


@pytest.fixture
def no_model(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Stub hermes to return MERGE and capture gh calls."""
    calls: dict[str, Any] = {"gh": []}
    from gameplan import hermes as hermes_mod

    class _R:
        raw_output = "MERGE"
        summary = ""
        cost_usd = 0.001

    monkeypatch.setattr(
        hermes_mod, "run_hermes_chat",
        lambda **kw: _R(),
    )
    real_merge = gh_ops.merge_pr
    monkeypatch.setattr(
        gh_ops, "merge_pr",
        lambda repo, number, **kw: (True, "") if calls.setdefault("merged", (repo, number)) else real_merge(repo, number, **kw),
    )
    return calls


class TestChecksFailing:
    def test_pending_is_not_failing(self) -> None:
        rollup = [{"name": "ci", "status": "IN_PROGRESS", "conclusion": ""}]
        assert _checks_failing(rollup) == []

    def test_completed_failure_is_failing(self) -> None:
        rollup = [{"name": "ci", "status": "COMPLETED", "conclusion": "FAILURE"}]
        assert _checks_failing(rollup) == ["ci"]

    def test_success_passes(self) -> None:
        rollup = [{"name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}]
        assert _checks_failing(rollup) == []


class TestMergePrHelper:
    def test_auto_flag_and_fallback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """--auto first; enablePullRequestAutoMerge error → retry without."""
        cmds: list[list[str]] = []

        def fake_run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
            cmds.append(list(cmd))  # merge_pr mutates cmd on fallback
            if "--auto" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 1, "", "GraphQL: enablePullRequestAutoMerge is disabled")
            return subprocess.CompletedProcess(cmd, 0, "merged", "")

        monkeypatch.setattr(subprocess, "run", fake_run)
        ok, _ = gh_ops.merge_pr("o/r", 42)
        assert ok is True
        assert "--auto" in cmds[0]
        assert "--auto" not in cmds[1]
        assert "--squash" in cmds[0] and "--delete-branch" in cmds[0]

    def test_other_errors_do_not_fallback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        cmds: list[list[str]] = []

        def fake_run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
            cmds.append(cmd)
            return subprocess.CompletedProcess(cmd, 1, "", "GraphQL: not found")

        monkeypatch.setattr(subprocess, "run", fake_run)
        ok, detail = gh_ops.merge_pr("o/r", 42)
        assert ok is False
        assert len(cmds) == 1
        assert "not found" in detail


class TestStep:
    def test_no_pr_url_is_a_no_op(self) -> None:
        result = DoMergePrStep().run(_state(pr_url=""), [_Profile()])
        # On the on-main discovery path there is legitimately
        # nothing to merge — the run completes, not fails.
        assert result.outcome == "no-op"

    def test_merged_happy_path(
        self, monkeypatch: pytest.MonkeyPatch, no_model: dict[str, Any]
    ) -> None:
        monkeypatch.setattr(gh_ops, "pr_view", lambda r, n: OPEN_CLEAN)
        result = DoMergePrStep().run(_state(), [_Profile()])
        assert result.outcome == "merged"
        assert no_model["merged"] == ("o/r", 42)

    def test_draft_pr_is_marked_ready_first(
        self, monkeypatch: pytest.MonkeyPatch, no_model: dict[str, Any]
    ) -> None:
        ready: list[int] = []
        monkeypatch.setattr(gh_ops, "pr_view", lambda r, n: {**OPEN_CLEAN, "isDraft": True})
        monkeypatch.setattr(gh_ops, "mark_pr_ready", lambda r, n: ready.append(n) is None)
        result = DoMergePrStep().run(_state(), [_Profile()])
        assert result.outcome == "merged"
        assert ready == [42]

    def test_closed_pr_needs_human(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(gh_ops, "pr_view", lambda r, n: {**OPEN_CLEAN, "state": "CLOSED"})
        result = DoMergePrStep().run(_state(), [_Profile()])
        assert result.outcome == "needs-human"
        assert "CLOSED" in result.summary

    def test_conflicting_is_a_routable_outcome(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            gh_ops, "pr_view", lambda r, n: {**OPEN_CLEAN, "mergeable": "CONFLICTING"})
        result = DoMergePrStep().run(_state(), [_Profile()])
        # Routable to do_resolve_conflicts; without the edge it
        # halts to needs-human exactly as before.
        assert result.outcome == "conflicting"
        assert "conflict" in result.summary.lower()

    def test_failing_checks_needs_human(self, monkeypatch: pytest.MonkeyPatch) -> None:
        view = {
            **OPEN_CLEAN,
            "statusCheckRollup": [
                {"name": "pytest", "status": "COMPLETED", "conclusion": "FAILURE"}],
        }
        monkeypatch.setattr(gh_ops, "pr_view", lambda r, n: view)
        result = DoMergePrStep().run(_state(), [_Profile()])
        assert result.outcome == "needs-human"
        assert "pytest" in result.summary

    def test_model_hold_needs_human(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(gh_ops, "pr_view", lambda r, n: OPEN_CLEAN)
        from gameplan import hermes as hermes_mod

        class _R:
            raw_output = "HOLD: validation summary admits doubt about edge cases"
            summary = ""
            cost_usd = 0.001

        monkeypatch.setattr(hermes_mod, "run_hermes_chat", lambda **kw: _R())
        result = DoMergePrStep().run(_state(), [_Profile()])
        assert result.outcome == "needs-human"
        assert "edge cases" in result.summary
        assert result.cost_usd == 0.001

    def test_unparseable_verdict_holds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Parse miss must NOT merge — an unmerged PR is recoverable."""
        monkeypatch.setattr(gh_ops, "pr_view", lambda r, n: OPEN_CLEAN)
        from gameplan import hermes as hermes_mod

        class _R:
            raw_output = "Well, let me think about this PR..."
            summary = ""
            cost_usd = 0.001

        monkeypatch.setattr(hermes_mod, "run_hermes_chat", lambda **kw: _R())
        merge_called = []
        monkeypatch.setattr(
            gh_ops, "merge_pr", lambda *a, **kw: merge_called.append(1) or (True, ""))
        result = DoMergePrStep().run(_state(), [_Profile()])
        assert result.outcome == "needs-human"
        assert merge_called == []

    def test_merge_failure_propagates(
        self, monkeypatch: pytest.MonkeyPatch, no_model: dict[str, Any]
    ) -> None:
        monkeypatch.setattr(gh_ops, "pr_view", lambda r, n: OPEN_CLEAN)
        monkeypatch.setattr(gh_ops, "merge_pr", lambda r, n, **kw: (False, "protected branch"))
        result = DoMergePrStep().run(_state(), [_Profile()])
        assert result.outcome == "failed"
        assert "protected branch" in result.summary
