"""trivial_diff tests — the ported Fast Classifier gate, plus the
do_validate_fix skip behavior and plan-field plumbing."""

from __future__ import annotations

from pathlib import Path

import pytest

from gameplan.plan import Gameplan, Step
from gameplan.steps.do_validate_fix import DoValidateFixStep
from gameplan.trivial_diff import is_trivial_diff


def _diff(files: list[str], plus: int, minus: int, body_token: str = "") -> str:
    """Build a minimal git-diff-shaped string."""
    parts = []
    per_file_plus = plus // max(len(files), 1)
    per_file_minus = minus // max(len(files), 1)
    for f in files:
        parts.append(f"diff --git a/{f} b/{f}")
        parts.append("--- a/" + f)
        parts.append("+++ b/" + f)
        parts.append("@@ -1,1 +1,1 @@")
        parts.extend("+new line" for _ in range(per_file_plus))
        parts.extend("-old line" for _ in range(per_file_minus))
        if body_token:
            parts.append(f"+{body_token}")
    return "\n".join(parts)


class TestIsTrivialDiff:
    def test_empty_is_not_trivial(self) -> None:
        assert not is_trivial_diff("")
        assert not is_trivial_diff("   \n  ")

    def test_small_single_file_passes(self) -> None:
        assert is_trivial_diff(_diff(["README.md"], plus=3, minus=2))

    def test_over_ten_lines_fails(self) -> None:
        assert not is_trivial_diff(_diff(["a.py"], plus=8, minus=4))

    def test_multi_file_fails(self) -> None:
        assert not is_trivial_diff(_diff(["a.py", "b.py"], plus=2, minus=2))

    def test_forbidden_tokens_fail_even_when_small(self) -> None:
        for tok in ("rename from", "->", "refactor", "moved to", "deprecated"):
            assert not is_trivial_diff(_diff(["a.ts"], plus=1, minus=1, body_token=tok)), tok

    def test_malformed_diff_defaults_to_non_trivial(self) -> None:
        assert not is_trivial_diff("+added\n+added2\n-no headers here")

    def test_rename_same_file_counts_as_one_file(self) -> None:
        diff = (
            "diff --git a/old.py b/old.py\n"
            "diff --git a/old.py b/old.py\n"
            "+x\n-x\n"
        )
        assert is_trivial_diff(diff)


class TestPlanField:
    def test_skip_trivial_defaults_false(self) -> None:
        s = Step.from_yaml({"id": "v", "step": "do_validate_fix"})
        assert s.skip_trivial is False

    def test_skip_trivial_loads(self, tmp_path: Path) -> None:
        plan_file = tmp_path / "p.yaml"
        plan_file.write_text(
            "name: p\nsteps:\n"
            "  - id: v\n    step: do_validate_fix\n    skip_trivial: true\n"
        )
        g = Gameplan.from_yaml(plan_file)
        assert g.steps[0].skip_trivial is True


class _Profile:
    name = "v"
    model_id = "k3"

    def render_prompt(self, state: dict) -> str:
        return "review"


class TestValidateGate:
    def test_trivial_diff_skips_the_model_call(self) -> None:
        state = {
            "skip_trivial": True,
            "diff": _diff(["README.md"], plus=2, minus=1),
        }
        result = DoValidateFixStep().run(state, [_Profile()])
        assert result.outcome == "trivial-skip"
        assert result.cost_usd == 0.0

    def test_flag_off_still_validates(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Flag off → the gate never fires and the step proceeds to
        # the validator call (stubbed here).
        from gameplan import hermes as hermes_mod

        called = {}

        def fake_run(profile, user_prompt, cwd, timeout, **kw):
            called["yes"] = True
            return hermes_mod.HermesResult(outcome="verified", summary="ok")

        monkeypatch.setattr(hermes_mod, "run_hermes_chat", fake_run)
        state = {"skip_trivial": False, "diff": _diff(["README.md"], plus=1, minus=0)}
        result = DoValidateFixStep().run(state, [_Profile()])
        assert called.get("yes") is True
        # The step normalizes hermes "verified" → validator vocabulary.
        assert result.outcome == "success"

    def test_non_trivial_diff_still_validates(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from gameplan import hermes as hermes_mod

        called = {}

        def fake_run(profile, user_prompt, cwd, timeout, **kw):
            called["yes"] = True
            return hermes_mod.HermesResult(outcome="verified", summary="ok")

        monkeypatch.setattr(hermes_mod, "run_hermes_chat", fake_run)
        state = {
            "skip_trivial": True,
            "diff": _diff(["a.py", "b.py"], plus=4, minus=4),
        }
        result = DoValidateFixStep().run(state, [_Profile()])
        assert called.get("yes") is True
        # The step normalizes hermes "verified" → validator vocabulary.
        assert result.outcome == "success"
