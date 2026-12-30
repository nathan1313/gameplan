"""openspec-context tests — the run consumes the plan.

fetch_issue renders openspec/changes/issue-<N>/ from the MAIN
checkout into state; do_attempt_fix appends it to the coder
prompt. Unplanned issues run exactly as before.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from gameplan.steps.fetch_issue import FetchIssueStep, load_openspec_context
from gameplan.steps.do_attempt_fix import DoAttemptFixStep


def _make_change(root: Path, n: int, artifacts: dict[str, str]) -> Path:
    change = root / "openspec" / "changes" / f"issue-{n}"
    for rel, text in artifacts.items():
        p = change / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return change


class TestLoadOpenspecContext:
    def test_empty_when_no_change(self, tmp_path: Path) -> None:
        assert load_openspec_context(str(tmp_path), 99) == ""

    def test_renders_artifacts_in_order(self, tmp_path: Path) -> None:
        _make_change(tmp_path, 99, {
            "tasks.md": "## 1. Do\n- [ ] 1.1 thing",
            "proposal.md": "# Why\nbroken",
            "design.md": "# Context\nlegacy",
            "specs/title/spec.md": "## Purpose\nrules",
        })
        ctx = load_openspec_context(str(tmp_path), 99)
        assert "change issue-99" in ctx
        # proposal → design → tasks → specs ordering.
        assert ctx.index("proposal.md") < ctx.index("design.md")
        assert ctx.index("design.md") < ctx.index("tasks.md")
        assert ctx.index("tasks.md") < ctx.index("specs/title/spec.md")
        assert "broken" in ctx and "1.1 thing" in ctx

    def test_empty_dir_yields_empty(self, tmp_path: Path) -> None:
        (tmp_path / "openspec" / "changes" / "issue-5").mkdir(parents=True)
        assert load_openspec_context(str(tmp_path), 5) == ""

    def test_truncates_to_budget(self, tmp_path: Path) -> None:
        _make_change(tmp_path, 7, {"proposal.md": "x" * 20_000})
        ctx = load_openspec_context(str(tmp_path), 7)
        assert len(ctx) <= 12_200  # budget + header slack
        assert "[truncated]" in ctx


class TestFetchIssuePopulates:
    def test_context_in_result(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _make_change(tmp_path, 42, {"proposal.md": "# Why\nplanned"})
        from gameplan import gh_ops

        monkeypatch.setattr(
            gh_ops, "get_issue",
            lambda repo, issue_number: {"title": "t", "body": "b", "labels": []},
        )
        state = {"project": "o/r", "ticket_id": 42, "project_dir": str(tmp_path)}
        result = FetchIssueStep().run(state, [])
        assert result.outcome == "fetched"
        assert "planned" in result.openspec_context

    def test_unplanned_issue_gets_empty_context(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from gameplan import gh_ops

        monkeypatch.setattr(
            gh_ops, "get_issue",
            lambda repo, issue_number: {"title": "t", "body": "b", "labels": []},
        )
        state = {"project": "o/r", "ticket_id": 42, "project_dir": str(tmp_path)}
        result = FetchIssueStep().run(state, [])
        assert result.openspec_context == ""


class _Profile:
    name = "coder"
    model_provider = "minimax"
    model_id = "MiniMax-M3"
    model_base_url = None
    system_prompt = ""
    prompt_template = ""
    budget_usd = None
    hive = None

    def render_prompt(self, state: Any) -> str:
        return "BASE PROMPT"


class TestAttemptFixAppends:
    def test_plan_appended_to_prompt(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from gameplan import hermes as hermes_mod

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
        state = {
            "project": "o/r",
            "ticket_id": 1,
            "openspec_context": "## OpenSpec plan (change issue-1)\ncontract",
        }
        DoAttemptFixStep().run(state, [_Profile()])
        assert captured["prompt"].startswith("BASE PROMPT")
        assert "contract" in captured["prompt"]

    def test_no_plan_prompt_unchanged(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from gameplan import hermes as hermes_mod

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
        DoAttemptFixStep().run({"project": "o/r", "ticket_id": 1}, [_Profile()])
        assert captured["prompt"] == "BASE PROMPT"
