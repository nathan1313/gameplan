"""Tests for the do_validate_fix step."""

from __future__ import annotations

import gameplan.steps  # noqa: F401  -- registers all steps via decorators
from gameplan.profile import Profile
from gameplan.step import instantiate_step


def test_do_validate_fix_step_instantiable():
    step = instantiate_step("do_validate_fix")
    assert step.name == "do_validate_fix"


# Parametric mapping test per OpenSpec `outcome-gate`.
_VALIDATE_FIX_MAPPING = [
    ("verified",      "success"),
    ("rejected",      "rejected"),
    ("infra-failure", "infra-failure"),
    ("needs-human",   "needs-human"),
    ("needs_human",   "needs-human"),
    # Unknown values pass through unchanged.
    ("something-new", "something-new"),
]


def _write_stub_profile(tmp_path) -> Profile:
    profile_path = tmp_path / "v.yaml"
    profile_path.write_text(
        "name: v\n"
        "model:\n"
        "  provider: openrouter\n"
        "  id: x/y\n"
        "system_prompt: stub\n"
        "prompt_template: |\n"
        "  stub"
    )
    return Profile.from_yaml(profile_path)


def test_do_validate_fix_outcome_mapping(tmp_path, monkeypatch):
    """Each hermes outcome is mapped to the expected validator step outcome."""
    from gameplan.hermes import HermesResult
    from gameplan.steps._helpers.results import ValidateFixResult

    seen = {}

    def fake_run_hermes_chat(*, profile, user_prompt, cwd, timeout):
        return HermesResult(outcome=seen["_outcome"], summary="stub")

    monkeypatch.setattr("gameplan.hermes.run_hermes_chat", fake_run_hermes_chat)
    profile = _write_stub_profile(tmp_path)
    step = instantiate_step("do_validate_fix")

    state = {"project": "x/y", "ticket_id": 1, "title": "t", "body": "b", "labels": []}
    for hermes_out, expected in _VALIDATE_FIX_MAPPING:
        seen["_outcome"] = hermes_out
        result = step.run(state=state, profiles=[profile])
        assert isinstance(result, ValidateFixResult)
        assert result.outcome == expected, (
            f"hermes {hermes_out!r} -> expected {expected!r}, got {result.outcome!r}"
        )


def test_do_validate_fix_unknown_hermes_outcome_passes_through(tmp_path, monkeypatch):
    """The validator's _map_outcome() passes 'unknown' through unchanged.

    The mapping table deliberately has no 'unknown' entry; the runner
    treats unknown as a halt signal (not retryable). This pins the
    passthrough so a future table change is intentional.
    """
    from gameplan.hermes import HermesResult
    from gameplan.steps._helpers.results import ValidateFixResult

    def fake_run_hermes_chat(*, profile, user_prompt, cwd, timeout):
        return HermesResult(outcome="unknown", summary="validator emitted no verdict")

    monkeypatch.setattr("gameplan.hermes.run_hermes_chat", fake_run_hermes_chat)
    profile = _write_stub_profile(tmp_path)
    step = instantiate_step("do_validate_fix")

    state = {"project": "x/y", "ticket_id": 1, "title": "t", "body": "b", "labels": []}
    result = step.run(state=state, profiles=[profile])
    assert isinstance(result, ValidateFixResult)
    # Passthrough: no 'unknown' entry in the mapping table.
    assert result.outcome == "unknown"
    # And it's NOT 'success' or 'rejected' (those would let the
    # runner advance or reframe incorrectly).
    assert result.outcome != "success"
    assert result.outcome != "rejected"
    assert result.outcome != "needs-human"


def test_do_validate_fix_renders_repo_and_issue_number(tmp_path, monkeypatch):
    """Validator template must render {{state.repo}} and {{state.issue_number}}.

    Regression: do_validate_fix previously omitted `repo` and `issue_number`
    from its render dict, so the validator profile's prompt_template emitted
    the literal text "{{state.repo}}" / "{{state.issue_number}}" instead of
    the real values, confusing the validator model.
    """
    from gameplan.hermes import HermesResult
    from gameplan.steps._helpers.results import ValidateFixResult

    profile_path = tmp_path / "validator.yaml"
    profile_path.write_text(
        "name: validator-test\n"
        "model:\n"
        "  provider: openrouter\n"
        "  id: x/y\n"
        "system_prompt: stub\n"
        "prompt_template: |\n"
        "  REPO: {{state.repo}}\n"
        "  ISSUE: #{{state.issue_number}}\n"
        "  BRANCH: {{state.branch}}\n"
    )
    profile = Profile.from_yaml(profile_path)

    seen = {}

    def fake_run_hermes_chat(*, profile, user_prompt, cwd, timeout):
        seen["user_prompt"] = user_prompt
        return HermesResult(outcome="verified", summary="ok")

    monkeypatch.setattr("gameplan.hermes.run_hermes_chat", fake_run_hermes_chat)

    step = instantiate_step("do_validate_fix")
    state = {
        "project": "example/project",
        "ticket_id": 122,
        "title": "Title field rejects commas",
        "body": "When I type a comma, the field errors.",
        "branch": "iacp/autofix-122",
        "coder_summary": "Tweaked validation regex.",
    }
    result = step.run(state=state, profiles=[profile])

    assert isinstance(result, ValidateFixResult)
    prompt = seen["user_prompt"]
    assert "REPO: example/project" in prompt, prompt
    assert "ISSUE: #122" in prompt, prompt
    assert "BRANCH: iacp/autofix-122" in prompt, prompt
    # The literal placeholders must not leak.
    assert "{{state.repo}}" not in prompt
    assert "{{state.issue_number}}" not in prompt


def test_validator_mapping_table_excludes_unknown():
    """Document that 'unknown' is intentionally NOT in the validator mapping."""
    from gameplan.steps import do_validate_fix
    assert "unknown" not in do_validate_fix._HERMES_TO_VALIDATOR_OUTCOME
    # Sanity: the table has the values we DO expect.
    assert "verified" in do_validate_fix._HERMES_TO_VALIDATOR_OUTCOME
    assert "rejected" in do_validate_fix._HERMES_TO_VALIDATOR_OUTCOME
