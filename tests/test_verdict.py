"""verdict tests — the ported VERDICT contract and its consumers."""

from __future__ import annotations

from typing import Any

import pytest

from gameplan.verdict import (
    REJECTED,
    UNKNOWN,
    VERIFIED,
    extract_verdict,
    verdict_to_outcome,
)


class TestExtractVerdict:
    def test_strict_canonical(self) -> None:
        assert extract_verdict("Reviewed everything.\nVERDICT: VERIFIED") == VERIFIED
        assert extract_verdict("Problems found.\nVERDICT: REJECTED") == REJECTED

    def test_lenient_case_drift(self) -> None:
        # k3/M3 drift to title/sentence case when reasoning out loud
        # (old-system comment — don't be brittle on top of drift).
        assert extract_verdict("verdict: VERIFIED") == VERIFIED
        assert extract_verdict("Verdict: Rejected") == REJECTED

    def test_last_match_wins_over_citations(self) -> None:
        # gameplan run a3cb7034: the model quotes another agent's
        # verdict-shaped line mid-reasoning; its OWN verdict is last.
        text = (
            "The coder claimed VERDICT: VERIFIED in its report, but\n"
            "the diff shows otherwise.\n"
            "VERDICT: REJECTED"
        )
        assert extract_verdict(text) == REJECTED

    def test_unknown_on_miss(self) -> None:
        assert extract_verdict("no verdict here") == UNKNOWN
        assert extract_verdict("") == UNKNOWN
        assert extract_verdict("VERDICT: MAYBE") == UNKNOWN

    def test_verdict_to_outcome_maps_per_caller(self) -> None:
        assert verdict_to_outcome(VERIFIED, verified="v", rejected="r", unknown="u") == "v"
        assert verdict_to_outcome(REJECTED, verified="v", rejected="r", unknown="u") == "r"
        assert verdict_to_outcome(UNKNOWN, verified="v", rejected="r", unknown="u") == "u"


class _Profile:
    name = "validator"
    model_provider = "openrouter"
    model_id = "m"
    model_base_url = None
    system_prompt = ""
    prompt_template = ""
    budget_usd = None
    hive = None

    def render_prompt(self, state: Any) -> str:
        return "review this"


class TestValidatorVerdict:
    def _run(self, monkeypatch: pytest.MonkeyPatch, raw: str, outcome: str = "fixed"):
        from gameplan import hermes as hermes_mod
        from gameplan.steps.do_validate_fix import DoValidateFixStep

        def _make(oc: str) -> Any:
            class _R:
                summary = "review body"
                cost_usd = 0.01
                raw_output = raw
                session_id = ""
                outcome = oc

            return _R()

        monkeypatch.setattr(
            hermes_mod, "run_hermes_chat", lambda **kw: _make(outcome))
        state = {"project": "o/r", "ticket_id": 1, "expected_branch": "b"}
        return DoValidateFixStep().run(state, [_Profile()])

    def test_verdict_rejected_wins_over_outcome_fixed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The whole point: the validator's VERDICT line is
        authoritative even when the generic OUTCOME parse disagrees."""
        result = self._run(
            monkeypatch,
            "Analysis...\nOUTCOME: fixed\nMore analysis.\nVERDICT: REJECTED",
            outcome="fixed",
        )
        assert result.outcome == "rejected"
        assert result.verdict == "REJECTED"

    def test_verdict_verified(self, monkeypatch: pytest.MonkeyPatch) -> None:
        result = self._run(monkeypatch, "Looks right.\nVERDICT: VERIFIED")
        assert result.outcome == "success"  # step vocabulary, like the map
        assert result.verdict == "VERIFIED"

    def test_unknown_falls_back_to_generic_parse(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result = self._run(monkeypatch, "no verdict line", outcome="verified")
        # The validator's _map_outcome normalizes hermes "verified"
        # → "success" (same normalization the trivial-gate tests saw).
        assert result.outcome == "success"
        assert result.verdict == "UNKNOWN"
