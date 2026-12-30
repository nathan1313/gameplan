"""Tests for gameplan.profile + gameplan.profile_loader."""

from __future__ import annotations

import pytest

from gameplan.profile import Profile
from gameplan.profile_loader import (
    DEFAULT_PROFILES_DIR,
    InvalidProfile,
    ProfileLoader,
    ProfileNotFound,
)


VALID_PROFILE_YAML = """
name: example-coder
model:
  provider: minimax-oauth
  id: MiniMax-M3
  base_url: https://api.minimax.io/anthropic
system_prompt: |
  You are a senior iOS engineer.
  Fix the issue and report OUTCOME: fixed|cannot-fix.
prompt_template: |
  Issue: {{state.issue.title}}
  Body: {{state.issue.body}}
budget_usd: 0.05
parameters:
  temperature: 0.7
  max_tokens: 8000
"""


def test_from_yaml_parses_required_fields(tmp_path):
    """Required YAML fields populate the Profile dataclass."""
    p = tmp_path / "example-coder.yaml"
    p.write_text(VALID_PROFILE_YAML)
    profile = Profile.from_yaml(p)
    assert profile.name == "example-coder"
    assert profile.model_provider == "minimax-oauth"
    assert profile.model_id == "MiniMax-M3"
    assert profile.model_base_url == "https://api.minimax.io/anthropic"
    assert "senior iOS engineer" in profile.system_prompt
    assert "{{state.issue.title}}" in profile.prompt_template
    assert profile.budget_usd == 0.05
    assert profile.parameters == {"temperature": 0.7, "max_tokens": 8000}


def test_from_yaml_missing_required_field_does_not_raise_keyerror(tmp_path):
    """Missing required fields return a Profile with empty strings
    instead of raising KeyError. Validation is done by validate().
    ProfileLoader wraps that in InvalidProfile for friendlier UX.
    """
    p = tmp_path / "bad.yaml"
    p.write_text("name: x\nmodel:\n  provider: y\n")
    # No exception — Profile is built with empty fields
    profile = Profile.from_yaml(p)
    assert profile.name == "x"
    assert profile.model_provider == "y"
    # But validate() catches the missing fields
    errors = profile.validate()
    assert "model.id is required" in errors


def test_validate_returns_errors_for_invalid_profile(tmp_path):
    """validate() lists all missing required fields."""
    p = tmp_path / "partial.yaml"
    p.write_text("name: x\n")
    profile = Profile.from_yaml(p)
    errors = profile.validate()
    assert "model.provider is required" in errors
    assert "model.id is required" in errors
    assert "system_prompt is required" in errors
    assert "prompt_template is required" in errors


def test_validate_rejects_negative_budget(tmp_path):
    """budget_usd < 0 is invalid."""
    p = tmp_path / "neg.yaml"
    p.write_text("""name: x
model:
  provider: y
  id: z
system_prompt: a
prompt_template: b
budget_usd: -1
""")
    profile = Profile.from_yaml(p)
    errors = profile.validate()
    assert any("budget_usd must be >= 0" in e for e in errors)


def test_validate_moa_strategy_must_be_valid(tmp_path):
    """moa.strategy outside the enum triggers an error."""
    p = tmp_path / "bad_moa.yaml"
    p.write_text("""name: x
model:
  provider: y
  id: z
system_prompt: a
prompt_template: b
moa:
  parallel: true
  strategy: invalid_mode
""")
    profile = Profile.from_yaml(p)
    errors = profile.validate()
    assert any("moa.strategy must be" in e for e in errors)


def test_validate_moa_strategy_optional(tmp_path):
    """moa without strategy is fine (operator may add later)."""
    p = tmp_path / "no_strategy.yaml"
    p.write_text("""name: x
model:
  provider: y
  id: z
system_prompt: a
prompt_template: b
moa:
  parallel: true
""")
    profile = Profile.from_yaml(p)
    errors = profile.validate()
    assert errors == []


def test_render_prompt_substitutes_state_vars():
    """{{state.X}} placeholders are replaced; literal braces are not."""
    profile = Profile(
        name="t", model_provider="x", model_id="y",
        system_prompt="sys",
        prompt_template="Title: {{state.issue.title}}\nJSON: {\"key\": \"value\"}",
    )
    out = profile.render_prompt({
        "issue": {"title": "Bug #573", "body": "..."},
    })
    assert "Title: Bug #573" in out
    # Literal braces preserved (would crash with format_map)
    assert '{"key": "value"}' in out


def test_render_prompt_unmatched_placeholder_kept_literal():
    """Unknown state paths leave the placeholder literal for debugging."""
    profile = Profile(
        name="t", model_provider="x", model_id="y",
        system_prompt="sys",
        prompt_template="{{state.known}} and {{state.unknown}} remain.",
    )
    out = profile.render_prompt({"known": "X"})
    assert "X and {{state.unknown}} remain." in out
    # Specifically the {{known}} resolved but {{state.unknown}} did not.
    assert "X" in out
    assert "{{state.known}}" not in out
    assert "{{state.unknown}}" in out


def test_to_yaml_round_trip(tmp_path):
    """Profile.to_yaml + Profile.from_yaml preserves all fields."""
    p = tmp_path / "round.yaml"
    p.write_text(VALID_PROFILE_YAML)
    original = Profile.from_yaml(p)
    p.write_text(original.to_yaml())
    restored = Profile.from_yaml(p)
    assert restored.name == original.name
    assert restored.model_provider == original.model_provider
    assert restored.model_id == original.model_id
    assert restored.model_base_url == original.model_base_url
    assert restored.system_prompt == original.system_prompt
    assert restored.prompt_template == original.prompt_template
    assert restored.budget_usd == original.budget_usd
    assert restored.parameters == original.parameters


def test_loader_load_returns_profile(tmp_profiles_dir):
    """ProfileLoader.load(name) returns the parsed profile."""
    profile_file = tmp_profiles_dir / "example-coder.yaml"
    profile_file.write_text(VALID_PROFILE_YAML)
    loader = ProfileLoader(tmp_profiles_dir)
    profile = loader.load("example-coder")
    assert profile.name == "example-coder"
    assert profile.model_id == "MiniMax-M3"


def test_loader_load_missing_raises_not_found(tmp_profiles_dir):
    """ProfileLoader.load with a name that doesn't exist raises ProfileNotFound."""
    loader = ProfileLoader(tmp_profiles_dir)
    with pytest.raises(ProfileNotFound):
        loader.load("nonexistent-profile")


def test_loader_load_invalid_raises_invalid(tmp_profiles_dir):
    """ProfileLoader.load on a file that fails validate raises InvalidProfile."""
    (tmp_profiles_dir / "bad.yaml").write_text("name: x\n")
    loader = ProfileLoader(tmp_profiles_dir)
    with pytest.raises(InvalidProfile):
        loader.load("bad")


def test_loader_load_all_validates_each(tmp_profiles_dir):
    """load_all() loads every profile; first invalid stops the loop."""
    (tmp_profiles_dir / "a.yaml").write_text(VALID_PROFILE_YAML)
    (tmp_profiles_dir / "b.yaml").write_text("name: x\n")  # missing fields
    loader = ProfileLoader(tmp_profiles_dir)
    with pytest.raises(InvalidProfile):
        loader.load_all()


def test_loader_list_names_sorted(tmp_profiles_dir):
    """list_names returns basenames in sorted order."""
    (tmp_profiles_dir / "z.yaml").write_text(VALID_PROFILE_YAML)
    (tmp_profiles_dir / "a.yaml").write_text(VALID_PROFILE_YAML)
    (tmp_profiles_dir / "m.yaml").write_text(VALID_PROFILE_YAML)
    loader = ProfileLoader(tmp_profiles_dir)
    assert loader.list_names() == ["a", "m", "z"]


def test_loader_save_round_trip(tmp_profiles_dir):
    """loader.save writes the YAML; loader.load reads it back."""
    profile = Profile(
        name="my-profile", model_provider="x", model_id="y",
        system_prompt="sys", prompt_template="Prompt: {{state.x}}",
    )
    loader = ProfileLoader(tmp_profiles_dir)
    loader.save(profile)
    loaded = loader.load("my-profile")
    assert loaded.name == "my-profile"
    assert loaded.prompt_template == "Prompt: {{state.x}}"


def test_loader_load_all_empty_dir_returns_empty(tmp_profiles_dir):
    """load_all() on a directory with no YAML files returns {}."""
    loader = ProfileLoader(tmp_profiles_dir)
    assert loader.load_all() == {}
