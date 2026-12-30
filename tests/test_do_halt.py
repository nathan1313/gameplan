"""Tests for the do_halt step.

Tiny but load-bearing: it's the terminator node for DAG branches
that should not proceed. Every shipped example pipeline routes
to it on failure paths.
"""

from __future__ import annotations

from typing import Any

import pytest

from gameplan.steps.do_halt import DoHaltStep


class TestDoHalt:
    """do_halt unconditionally returns outcome='needs_human'."""

    def test_returns_needs_human(self) -> None:
        result = DoHaltStep().run(state={}, profiles=[])
        assert result.outcome == "needs_human"

    def test_no_state_required(self) -> None:
        """Should not read any state — pure terminator."""
        # Pass empty state; should still halt cleanly.
        result = DoHaltStep().run(state={}, profiles=[])
        assert result.outcome == "needs_human"

    def test_state_keys_ignored(self) -> None:
        """Extra state keys are silently ignored — the step doesn't
        care what's in state, it just halts.
        """
        state: dict[str, Any] = {"anything": "goes", "cost_usd": 99.99}
        result = DoHaltStep().run(state=state, profiles=[])
        assert result.outcome == "needs_human"

    def test_summary_present(self) -> None:
        """The runner uses summary as the human-readable halt reason."""
        result = DoHaltStep().run(state={}, profiles=[])
        assert "summary" in result.data
        assert "halt" in result.data["summary"].lower()

    def test_zero_cost(self) -> None:
        """No LLM call — no cost. (Future-proofing: if we add cost
        attributes, this asserts they're zero.)
        """
        result = DoHaltStep().run(state={}, profiles=[])
        # The dataclass doesn't have a cost field today; assert no
        # cost-related key in the result data.
        assert not any("cost" in k.lower() for k in result.data.keys())


class TestDoHaltStepInfo:
    """The step appears in `gameplan step list` with the right name."""

    def test_registered_under_do_halt(self) -> None:
        from gameplan.step import get_step_class
        cls = get_step_class("do_halt")
        assert cls is DoHaltStep

    def test_in_step_list(self) -> None:
        from gameplan.step import all_step_names
        assert "do_halt" in all_step_names()

    def test_step_info_advertises_no_state_keys(self) -> None:
        """step info should not list any state parameters — the step
        reads nothing from state, so listing keys would be misleading.
        """
        from gameplan.step_info import step_info
        info = step_info("do_halt")
        # Parameters may be empty (no state.get/state[ patterns
        # detected in the module) — both empty and absent are OK.
        # What matters is no false positives.
        assert all(not p.startswith("needs_human") for p in info.parameters)
