"""reframe + failure-routing tests — a matching edge beats the halt,
and do_reframe feeds guidance into the retry."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from gameplan.plan import Edge, Gameplan, Step

from tests.test_conditional_routing import git_repo, _run_plan, _plan  # noqa: F401


class TestFailureRouting:
    def test_rejected_routes_to_reframe_instead_of_halting(
        self, tmp_path: Path, git_repo: Path
    ) -> None:
        """The reframe loop's foundation: a validator rejection with a
        matching edge routes; the run continues instead of halting."""
        plan = _plan(
            ["validate", "reframe", "retry"],
            [
                {"source": "validate", "target": "reframe", "condition": "rejected"},
                {"source": "reframe", "target": "retry"},
            ],
        )
        log, status = _run_plan(
            tmp_path, git_repo, plan,
            {"validate": "rejected", "reframe": "reframed", "retry": "success"},
        )
        assert log == ["validate", "reframe", "retry"]
        assert status == "completed"

    def test_failure_with_no_matching_edge_still_halts(
        self, tmp_path: Path, git_repo: Path
    ) -> None:
        plan = _plan(
            ["validate", "reframe"],
            [{"source": "validate", "target": "reframe", "condition": "rejected"}],
        )
        # needs-human has no edge → halt stands.
        log, status = _run_plan(
            tmp_path, git_repo, plan,
            {"validate": "needs-human", "reframe": "reframed"},
        )
        assert log == ["validate"]
        assert status != "completed"

    def test_unconditional_edge_routes_failures_too(
        self, tmp_path: Path, git_repo: Path
    ) -> None:
        """Documented semantics: an unconditional edge out of a
        fallible step activates for EVERY outcome including
        failures — plans should condition edges off fallible steps."""
        plan = _plan(["a", "b"], [{"source": "a", "target": "b"}])
        log, status = _run_plan(
            tmp_path, git_repo, plan, {"a": "rejected", "b": "success"},
        )
        assert log == ["a", "b"]
        assert status == "completed"


# ------------------------------------------------------------------
# do_reframe
# ------------------------------------------------------------------

class _Profile:
    name = "reframe-m3"
    model_provider = "minimax"
    model_id = "MiniMax-M3"
    model_base_url = None
    system_prompt = ""
    prompt_template = ""
    budget_usd = None
    hive = None


class TestReframe:
    def test_reframed_with_guidance(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from gameplan import hermes as hermes_mod
        from gameplan.steps.do_reframe import DoReframeStep

        class _R:
            summary = "You fixed the symptom; the invariant lives in the store layer."
            raw_output = ""
            cost_usd = 0.01

        monkeypatch.setattr(hermes_mod, "run_hermes_chat", lambda **kw: _R())
        state = {
            "ticket_id": 7,
            "title": "t",
            "body": "b",
            "summary": "coder tried X",
            "failures": [{"step": "validate", "summary": "rejected: wrong layer"}],
        }
        result = DoReframeStep().run(state, [_Profile()])
        assert result.outcome == "reframed"
        assert "store layer" in result.reframe_guidance

    def test_empty_guidance_needs_human(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from gameplan import hermes as hermes_mod
        from gameplan.steps.do_reframe import DoReframeStep

        class _R:
            summary = ""
            raw_output = ""
            cost_usd = 0.0

        monkeypatch.setattr(hermes_mod, "run_hermes_chat", lambda **kw: _R())
        result = DoReframeStep().run({"ticket_id": 7}, [_Profile()])
        assert result.outcome == "needs-human"

    def test_no_profile_needs_human(self) -> None:
        from gameplan.steps.do_reframe import DoReframeStep

        result = DoReframeStep().run({"ticket_id": 7}, [])
        assert result.outcome == "needs-human"


class TestAttemptFixUsesGuidance:
    def test_reframe_guidance_appended(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from gameplan import hermes as hermes_mod
        from gameplan.steps.do_attempt_fix import DoAttemptFixStep

        captured: dict[str, str] = {}

        class _R:
            outcome = "fixed"
            summary = "done"
            branch = "b"
            cost_usd = 0.0
            raw_output = ""

        def fake_run(profile: Any, user_prompt: str, **kw: Any) -> Any:
            captured["prompt"] = user_prompt
            return _R()

        monkeypatch.setattr(hermes_mod, "run_hermes_chat", fake_run)

        class _P(_Profile):
            def render_prompt(self, state: Any) -> str:
                return "BASE"

        state = {
            "project": "o/r",
            "ticket_id": 7,
            "reframe_guidance": "wrong layer; fix the store invariant",
        }
        DoAttemptFixStep().run(state, [_P()])
        assert "wrong layer" in captured["prompt"]
        assert "Reframe" in captured["prompt"]
