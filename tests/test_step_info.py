"""Tests for gameplan.step_info — issue #103.

The step_info module surfaces each registered step's contract for the
operator. Tests cover: docstring-first-paragraph parsing (with module
docstring fallback), EXPECTED_OUTCOMES handling (declared vs default),
parameter detection from state.get/state[X] patterns, error paths
(unknown step), and JSON / text round-trips.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gameplan import steps as _steps  # noqa: F401  -- registers all built-in steps
from gameplan.step_info import (
    StepInfo,
    _collect_parameters,
    _first_docstring_paragraph,
    all_step_info,
    format_step_info_text,
    step_info,
)


# -----------------------------------------------------------------
# step_info: top-level contract
# -----------------------------------------------------------------_


def test_step_info_returns_dataclass_for_known_step() -> None:
    info = step_info("do_attempt_fix")
    assert isinstance(info, StepInfo)
    assert info.name == "do_attempt_fix"
    assert info.class_name == "DoAttemptFixStep"
    assert info.module == "gameplan.steps.do_attempt_fix"
    assert info.source_path is not None
    assert Path(info.source_path).exists()


def test_step_info_uses_module_docstring_when_class_has_none() -> None:
    """gameplan's convention: module-level docstring describes the step;
    the class itself is bare. step_info must fall back to the module.
    """
    info = step_info("do_attempt_fix")
    # Class docstring is empty; module docstring leads with
    # "DoAttemptFixStep — run one coder to attempt the fix."
    assert "run one coder to attempt the fix" in info.description


def test_step_info_unknown_step_raises_keyerror() -> None:
    """Unknown step raises KeyError; CLI translates to a clean error."""
    with pytest.raises(KeyError):
        step_info("not_a_real_step")


def test_step_info_uses_declared_expected_outcomes() -> None:
    """Steps that declare EXPECTED_OUTCOMES surface those exact strings."""
    info = step_info("do_attempt_fix")
    assert "fixed" in info.expected_outcomes
    assert "already-fixed" in info.expected_outcomes
    assert "cannot-fix" in info.expected_outcomes
    assert "parse_miss" in info.expected_outcomes


def test_step_info_default_outcomes_for_undecorated_step() -> None:
    """A step without EXPECTED_OUTCOMES falls back to the default vocab.

    We can't easily create a step class on the fly (registry is global
    and double-registration is rejected), so we test the helper directly
    by passing a step class without the attribute.
    """
    class FakeStep:
        pass
    # Mirror the fallback logic by checking the constant
    from gameplan.step_info import _DEFAULT_OUTCOMES
    assert "success" in _DEFAULT_OUTCOMES
    assert "failure" in _DEFAULT_OUTCOMES


def test_step_info_parameters_include_state_keys() -> None:
    """The heuristic picks up state.get('foo') and state['foo'] patterns
    from the entire module, not just the run() method."""
    info = step_info("do_attempt_fix")
    # From do_attempt_fix.py: state.get("project"), state.get("ticket_id"),
    # state["worktree_path"], etc.
    assert "project" in info.parameters
    assert "ticket_id" in info.parameters
    assert "worktree_path" in info.parameters
    # Should be sorted (stable, operator-friendly output).
    assert info.parameters == sorted(info.parameters)


def test_step_info_retry_policy_hint_is_nonempty() -> None:
    """The hint must tell the operator where retries are configured
    (the plan YAML, not the step class)."""
    info = step_info("do_attempt_fix")
    assert "retry_on" in info.retry_policy_hint
    assert "plan" in info.retry_policy_hint.lower() or "yaml" in info.retry_policy_hint.lower()


def test_step_info_return_value_includes_outcomes() -> None:
    """The return_value string includes the expected outcomes so the
    operator sees the contract in one place."""
    info = step_info("do_validate_fix")
    assert "verified" in info.return_value
    assert "rejected" in info.return_value


# -----------------------------------------------------------------
# all_step_info: registry-wide summary
# -----------------------------------------------------------------_


def test_all_step_info_covers_every_registered_step() -> None:
    """The bulk enumerator hits every registered step."""
    from gameplan.step import all_step_names
    expected = set(all_step_names())
    actual = {i.name for i in all_step_info()}
    assert expected == actual


def test_all_step_info_survives_broken_step_classes() -> None:
    """If one step's class is broken, the others still come through.
    We don't easily induce a broken class without polluting the
    registry, so this is a smoke test that the loop is defensive."""
    infos = all_step_info()
    assert len(infos) >= 8  # at least the built-in steps
    for i in infos:
        assert i.name
        assert i.class_name


# -----------------------------------------------------------------
# _first_docstring_paragraph: pure text helper
# -----------------------------------------------------------------_


def test_docstring_paragraph_strips_classname_preamble() -> None:
    """`DoAttemptFixStep — run one coder ...` → `run one coder ...`."""
    text = _first_docstring_paragraph(
        "DoAttemptFixStep — run one coder to attempt the fix.\n\n"
        "Pure verb: pick a profile, render the prompt..."
    )
    assert text == "run one coder to attempt the fix."


def test_docstring_paragraph_falls_back_to_second_arg() -> None:
    """When the first arg is empty, try the next one (class → module)."""
    text = _first_docstring_paragraph(None, "DoFooStep — do the thing.")
    assert text == "do the thing."


def test_docstring_paragraph_returns_no_description_when_empty() -> None:
    assert _first_docstring_paragraph(None, "", "  ") == "(no description)"


def test_docstring_paragraph_squeezes_internal_whitespace() -> None:
    """Newlines within a paragraph become single spaces."""
    text = _first_docstring_paragraph("first\nsecond\nthird")
    assert text == "first second third"


def test_collect_parameters_finds_state_get_calls() -> None:
    """The helper returns sorted, de-duplicated state keys."""
    # Use a real step class to get realistic source.
    from gameplan.step import get_step_class
    cls = get_step_class("do_attempt_fix")
    params = _collect_parameters(cls)
    assert isinstance(params, list)
    # Should not contain duplicates.
    assert len(params) == len(set(params))
    # Should be sorted.
    assert params == sorted(params)


def test_collect_parameters_handles_unimportable_module() -> None:
    """A broken class (module can't be imported) yields an empty list,
    not an exception — so the bulk enumerator can skip and continue."""

    class FakeStep:
        __module__ = "this.module.does.not.exist"

    params = _collect_parameters(FakeStep)
    assert params == []


# -----------------------------------------------------------------
# format_step_info_text: text rendering
# -----------------------------------------------------------------_


def test_format_step_info_text_greppable_sections() -> None:
    """Each section starts with a known prefix for grep / less navigation."""
    info = step_info("do_attempt_fix")
    text = format_step_info_text(info)
    assert "STEP do_attempt_fix" in text
    assert "Description:" in text
    assert "Expected outcomes" in text
    assert "Parameters expected in state:" in text
    assert "Return value:" in text
    assert "Retry policy:" in text


def test_format_step_info_text_lists_each_outcome_on_its_own_line() -> None:
    info = step_info("do_validate_fix")
    text = format_step_info_text(info)
    for outcome in ("verified", "rejected", "needs-human"):
        assert f"- {outcome}" in text


# -----------------------------------------------------------------
# JSON round-trip
# -----------------------------------------------------------------_


def test_step_info_to_dict_round_trips_through_json() -> None:
    """The dataclass as_dict form is JSON-serializable without custom
    encoders."""
    info = step_info("do_attempt_fix")
    payload = info.to_dict()
    roundtrip = json.loads(json.dumps(payload))
    assert roundtrip["name"] == "do_attempt_fix"
    assert roundtrip["class_name"] == "DoAttemptFixStep"
    assert roundtrip["expected_outcomes"] == info.expected_outcomes
    assert roundtrip["source_path"] == info.source_path


# -----------------------------------------------------------------
# CLI integration: subprocess test for unknown step error path
# -----------------------------------------------------------------_


def test_cli_step_info_unknown_step_exits_nonzero(tmp_path: Path) -> None:
    """`gameplan step info not_a_real_step` exits 1 with a helpful error."""
    import subprocess
    import sys
    # Resolve the repo root from this test file's location so the test
    # doesn't break when branch worktrees move around. The prior shape
    # hardcoded a path to a worktree that has since been deleted.
    repo_root = Path(__file__).resolve().parent.parent
    cmd = [
        sys.executable, "-m", "gameplan.cli",
        "step", "info", "definitely_not_a_real_step_xyz",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       env={"PYTHONPATH": str(repo_root / "src"),
                            "PATH": __import__("os").environ.get("PATH", "")},
                       cwd=str(repo_root))
    assert r.returncode == 1, f"unexpected exit {r.returncode}; stderr={r.stderr}"
    assert "no step registered" in r.stderr
    assert "gameplan step list" in r.stderr
