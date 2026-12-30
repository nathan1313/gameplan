"""Tests for gameplan.only_step — issue #111.

`--only-step <step_id>` truncates a plan at the named step. The runner
walks every step declared before the named one (so state hydrates
naturally) and the named step itself, then stops.

These tests cover the truncation primitive + the CLI argparse plumbing.
End-to-end execution (lock + worktree + Runner.run) is intentionally
NOT covered here — it would require a real project_dir and hermes
runtime, and is exercised by test_runner.py.
"""

from __future__ import annotations

import pytest

from gameplan.only_step import (
    OnlyStepDeferredUnsupported,
    OnlyStepEdgesUnsupported,
    OnlyStepNotFound,
    format_only_step_banner,
    truncate_plan_to_step,
)
from gameplan.plan import Gameplan, Step


# -----------------------------------------------------------------
# truncate_plan_to_step: happy path
# -----------------------------------------------------------------_


def _make_step(step_id: str, name: str = "fetch_issue", defer: bool = False) -> Step:
    return Step(id=step_id, step=name, profiles=[], defer=defer)


def _make_plan(*step_ids: str) -> Gameplan:
    return Gameplan(
        name="test-plan",
        description="",
        steps=[_make_step(sid) for sid in step_ids],
        edges=[],
    )


def test_truncates_at_last_step() -> None:
    """Truncating at the last step keeps all steps."""
    plan = _make_plan("fetch", "code", "validate", "pr")
    truncated = truncate_plan_to_step(plan, "pr")
    assert [s.id for s in truncated.steps] == ["fetch", "code", "validate", "pr"]


def test_truncates_in_middle() -> None:
    """Truncating at a middle step drops everything after."""
    plan = _make_plan("fetch", "code", "validate", "pr")
    truncated = truncate_plan_to_step(plan, "validate")
    assert [s.id for s in truncated.steps] == ["fetch", "code", "validate"]


def test_truncates_at_first_step() -> None:
    """Truncating at the first step keeps only it (no prior hydration)."""
    plan = _make_plan("fetch", "code", "validate", "pr")
    truncated = truncate_plan_to_step(plan, "fetch")
    assert [s.id for s in truncated.steps] == ["fetch"]


def test_truncated_plan_has_no_edges() -> None:
    """The truncated plan clears `edges` even if the source had them.

    Edge-truncation is unsupported in v1; we reject plans with edges
    entirely. But if a future caller constructs a plan with edges and
    passes through here, the result should still be a valid linear plan.
    """
    plan = _make_plan("fetch", "code")
    plan.edges = []  # edges must be empty to pass the v1 gate; see other test
    truncated = truncate_plan_to_step(plan, "code")
    assert truncated.edges == []


def test_truncated_plan_preserves_step_attributes() -> None:
    """Step attributes (profiles, max_attempts, etc.) survive truncation."""
    step_fetch = _make_step("fetch")
    step_code = _make_step("code")
    step_code.profiles = ["coder"]
    step_code.max_attempts = 5
    plan = Gameplan(name="p", description="", steps=[step_fetch, step_code], edges=[])
    truncated = truncate_plan_to_step(plan, "code")
    code = truncated.steps[1]
    assert code.id == "code"
    assert code.profiles == ["coder"]
    assert code.max_attempts == 5


# -----------------------------------------------------------------
# truncate_plan_to_step: error paths
# -----------------------------------------------------------------_


def test_unknown_step_raises() -> None:
    plan = _make_plan("fetch", "code", "validate")
    with pytest.raises(OnlyStepNotFound) as excinfo:
        truncate_plan_to_step(plan, "nope")
    assert "nope" in str(excinfo.value)
    assert "fetch" in str(excinfo.value)
    assert "code" in str(excinfo.value)
    assert "validate" in str(excinfo.value)
    assert excinfo.value.plan_name == "test-plan"
    assert excinfo.value.step_id == "nope"
    assert excinfo.value.available == ["code", "fetch", "validate"]


def test_deferred_step_raises() -> None:
    plan = Gameplan(
        name="p",
        description="",
        steps=[
            _make_step("fetch"),
            _make_step("pr", defer=True),
        ],
        edges=[],
    )
    with pytest.raises(OnlyStepDeferredUnsupported) as excinfo:
        truncate_plan_to_step(plan, "pr")
    assert excinfo.value.step_id == "pr"
    assert "deferred" in str(excinfo.value).lower()


def test_edge_based_plan_raises() -> None:
    from gameplan.plan import Edge
    plan = _make_plan("a", "b")
    plan.edges = [Edge(source="a", target="b", condition=None)]
    with pytest.raises(OnlyStepEdgesUnsupported):
        truncate_plan_to_step(plan, "a")


# -----------------------------------------------------------------
# format_only_step_banner
# -----------------------------------------------------------------_


def test_banner_lists_included_and_skipped_counts() -> None:
    plan = _make_plan("fetch", "code", "validate", "pr")
    truncated = truncate_plan_to_step(plan, "code")
    banner = format_only_step_banner(truncated, "code", original_step_count=4)
    assert "--only-step" in banner
    assert "'code'" in banner
    assert "fetch" in banner
    assert "code" in banner
    # validate + pr are skipped (2 later steps)
    assert "skipping 2 later steps" in banner
    assert "2 of 4" in banner


def test_banner_for_last_step_says_zero_skipped() -> None:
    plan = _make_plan("fetch", "code", "validate")
    truncated = truncate_plan_to_step(plan, "validate")
    banner = format_only_step_banner(truncated, "validate", original_step_count=3)
    assert "skipping 0 later steps" in banner
    assert "3 of 3" in banner


def test_banner_for_first_step_does_not_crash() -> None:
    plan = _make_plan("fetch", "code", "validate")
    truncated = truncate_plan_to_step(plan, "fetch")
    banner = format_only_step_banner(truncated, "fetch", original_step_count=3)
    assert "--only-step" in banner
    # 2 later steps skipped
    assert "skipping 2 later steps" in banner


# -----------------------------------------------------------------
# CLI argparse plumbing
# -----------------------------------------------------------------_


def test_cli_help_lists_only_step_flag() -> None:
    """The CLI's argparse should advertise --only-step."""
    from gameplan.cli import build_parser
    parser = build_parser()
    # Find the run subparser
    sub_actions = [
        a for a in parser._actions
        if hasattr(a, "choices") and a.choices is not None and "run" in a.choices
    ]
    assert sub_actions, "no `run` subparser found"
    run_parser = sub_actions[0].choices["run"]  # type: ignore[index,union-attr]
    # argparse stores the flag's dest on the matched action; verify the
    # help string mentions --only-step
    flag_actions = [a for a in run_parser._actions if "--only-step" in (a.option_strings or [])]
    assert flag_actions, "no --only-step flag on run subparser"
    flag = flag_actions[0]
    assert flag.dest == "only_step"
    assert flag.metavar == "STEP_ID"
    assert flag.default is None
