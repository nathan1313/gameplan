"""validator-fallback + conflict-resolver tests."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest


# ------------------------------------------------------------------
# Validator fallback chain
# ------------------------------------------------------------------

class _VProfile:
    def __init__(self, name: str):
        self.name = name
        self.model_provider = "openrouter"
        self.model_id = f"model-{name}"
        self.model_base_url = None
        self.system_prompt = ""
        self.prompt_template = ""
        self.budget_usd = None
        self.hive = None

    def render_prompt(self, state: Any) -> str:
        return f"review as {self.name}"


class TestValidatorFallback:
    def _run(self, monkeypatch: pytest.MonkeyPatch, outcomes: list[str]):
        """outcomes[i] is the hermes outcome for candidates[i]."""
        from gameplan import hermes as hermes_mod
        from gameplan.steps.do_validate_fix import DoValidateFixStep

        calls: list[str] = []

        def fake_run(profile: Any, user_prompt: str, **kw: Any) -> Any:
            calls.append(profile.name)
            oc = outcomes[len(calls) - 1]

            class _R:
                summary = f"{profile.name} review"
                cost_usd = 0.01
                raw_output = ""
                session_id = ""
                outcome = oc

            return _R()

        monkeypatch.setattr(hermes_mod, "run_hermes_chat", fake_run)
        profiles = [_VProfile("coder"), _VProfile("k3"), _VProfile("m3")]
        state = {"project": "o/r", "ticket_id": 1, "expected_branch": "b"}
        return DoValidateFixStep().run(state, profiles), calls

    def test_primary_validator_wins_no_fallback(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result, calls = self._run(monkeypatch, ["verified"])
        assert calls == ["k3"]
        assert result.outcome == "success"
        assert result.fallback_used is False

    def test_infra_failure_falls_back_to_next_validator(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The old k3→M3 fallback: k3 dies (quota), M3 verdicts."""
        result, calls = self._run(monkeypatch, ["infra-failure", "verified"])
        assert calls == ["k3", "m3"]
        assert result.outcome == "success"
        assert result.fallback_used is True
        assert result.profile_name == "m3"

    def test_chain_exhaustion_surfaces_infra_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Key invariant: all validators dead → infra-failure,
        loud — never a silent verdict."""
        result, calls = self._run(
            monkeypatch, ["infra-failure", "infra-failure"],
        )
        assert calls == ["k3", "m3"]
        assert result.outcome == "infra-failure"


# ------------------------------------------------------------------
# do_resolve_conflicts
# ------------------------------------------------------------------

class _RProfile:
    name = "conflict-resolver-m3"
    model_provider = "minimax"
    model_id = "MiniMax-M3"
    model_base_url = None
    system_prompt = ""
    prompt_template = ""
    budget_usd = None
    hive = None


def _cp(cmd: list[str], rc: int, out: str = "", err: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(cmd, rc, out, err)


class TestResolveConflicts:
    def _state(self, tmp_path: Path) -> dict[str, Any]:
        return {
            "worktree_path": str(tmp_path),
            "ticket_id": 9,
            "title": "t",
            "expected_branch": "iacp/autofix-9-x",
        }

    def test_clean_merge_resolves_without_model(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from gameplan.steps.do_resolve_conflicts import DoResolveConflictsStep

        cmds: list[list[str]] = []

        def fake_run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
            cmds.append(cmd)
            if cmd[:2] == ["git", "merge"] and "--abort" not in cmd:
                return _cp(cmd, 0)  # clean merge
            return _cp(cmd, 0)

        monkeypatch.setattr(subprocess, "run", fake_run)
        result = DoResolveConflictsStep().run(self._state(tmp_path), [_RProfile()])
        assert result.outcome == "resolved"
        assert any(c[:2] == ["git", "push"] for c in cmds)

    def test_conflict_flow_delegates_to_resolver_and_pushes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from gameplan import hermes as hermes_mod
        from gameplan.steps.do_resolve_conflicts import DoResolveConflictsStep

        def fake_run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
            if cmd[:2] == ["git", "merge"] and "--abort" not in cmd:
                return _cp(cmd, 1, err="CONFLICT")
            if cmd[:3] == ["git", "diff", "--name-only"]:
                # First call: conflicted files; second (verify): clean.
                fake_run.diff_calls = getattr(fake_run, "diff_calls", 0) + 1
                out = "a.py\n" if fake_run.diff_calls == 1 else ""
                return _cp(cmd, 0, out=out)
            return _cp(cmd, 0)

        class _R:
            outcome = "fixed"
            summary = "resolved a.py"
            cost_usd = 0.01

        monkeypatch.setattr(subprocess, "run", fake_run)
        monkeypatch.setattr(hermes_mod, "run_hermes_chat", lambda **kw: _R())
        result = DoResolveConflictsStep().run(self._state(tmp_path), [_RProfile()])
        assert result.outcome == "resolved"
        assert "a.py" in result.summary

    def test_resolver_failure_aborts_merge(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from gameplan import hermes as hermes_mod
        from gameplan.steps.do_resolve_conflicts import DoResolveConflictsStep

        cmds: list[list[str]] = []

        def fake_run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
            cmds.append(cmd)
            if cmd[:2] == ["git", "merge"] and "--abort" not in cmd:
                return _cp(cmd, 1, err="CONFLICT")
            if cmd[:3] == ["git", "diff", "--name-only"]:
                return _cp(cmd, 0, out="a.py\n")
            return _cp(cmd, 0)

        class _R:
            outcome = "cannot-fix"
            summary = "semantic collision, needs product call"
            cost_usd = 0.01

        monkeypatch.setattr(subprocess, "run", fake_run)
        monkeypatch.setattr(hermes_mod, "run_hermes_chat", lambda **kw: _R())
        result = DoResolveConflictsStep().run(self._state(tmp_path), [_RProfile()])
        assert result.outcome == "needs-human"
        assert ["git", "merge", "--abort"] in cmds

    def test_resolver_lies_about_success_aborts(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Resolver says fixed but unmerged paths remain → abort."""
        from gameplan import hermes as hermes_mod
        from gameplan.steps.do_resolve_conflicts import DoResolveConflictsStep

        def fake_run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
            if cmd[:2] == ["git", "merge"] and "--abort" not in cmd:
                return _cp(cmd, 1, err="CONFLICT")
            if cmd[:3] == ["git", "diff", "--name-only"]:
                return _cp(cmd, 0, out="a.py\n")  # ALWAYS conflicted
            return _cp(cmd, 0)

        class _R:
            outcome = "fixed"
            summary = "done"
            cost_usd = 0.01

        monkeypatch.setattr(subprocess, "run", fake_run)
        monkeypatch.setattr(hermes_mod, "run_hermes_chat", lambda **kw: _R())
        result = DoResolveConflictsStep().run(self._state(tmp_path), [_RProfile()])
        assert result.outcome == "needs-human"
        assert "conflicts remain" in result.summary
