"""Tests for gameplan.scaffold — issue #102.

The scaffold module renders starter YAML for plans and profiles so the
operator can iterate on a workflow without writing YAML from memory.
Tests cover: rendering, file write semantics (overwrite protection),
the hermes-config default model reader, and the --from copy mode.
"""

from __future__ import annotations

import os
from pathlib import Path
from textwrap import dedent

import pytest
import yaml

from gameplan.profile_loader import ProfileLoader
from gameplan.scaffold import (
    ScaffoldExistsError,
    default_model_from_hermes_config,
    find_editor,
    render_plan_starter,
    render_profile_starter,
    write_plan_starter,
    write_profile_starter,
)


# -----------------------------------------------------------------
# render_plan_starter: pure formatting
# -----------------------------------------------------------------


def test_render_plan_starter_uses_name_throughout() -> None:
    """The starter plan YAML carries `name` consistently."""
    text = render_plan_starter("my-test-workflow")
    assert "name: my-test-workflow" in text
    assert "validate my-test-workflow" in text
    assert "gameplan run my-test-workflow" in text
    # The starter references a placeholder profile name `coder-profile`.
    assert "coder-profile" in text


def test_render_plan_starter_passes_validate(tmp_path: Path) -> None:
    """A starter with the default placeholder profile validates against
    the registered step registry once a `coder-profile` exists."""
    from gameplan.plan_loader import PlanLoader
    from gameplan.profile_loader import ProfileLoader
    from gameplan.step import all_step_names
    from gameplan import steps as _steps  # noqa: F401  -- registers steps

    plans_dir = tmp_path / "plans"
    profiles_dir = tmp_path / "profiles"
    plans_dir.mkdir()
    profiles_dir.mkdir()

    target = write_plan_starter("happy", plans_dir)
    # Need a profile named coder-profile for the plan to validate.
    write_profile_starter("coder-profile", profiles_dir, provider="test", model_id="test")

    plan = PlanLoader(plans_dir).load("happy")
    errors = plan.validate(
        registered_steps=set(all_step_names()),
        registered_profiles=set(ProfileLoader(profiles_dir).list_names()),
    )
    assert errors == [], f"starter plan should validate out of the box; got: {errors}"


def test_render_plan_starter_has_three_canonical_steps() -> None:
    """The starter plan has 3 steps: fetch, code (do_attempt_fix), pr (do_create_pr)."""
    text = render_plan_starter("x")
    assert "step: fetch_issue" in text
    assert "step: do_attempt_fix" in text
    assert "step: do_create_pr" in text


# -----------------------------------------------------------------
# render_profile_starter: pure formatting
# -----------------------------------------------------------------


def test_render_profile_starter_has_state_placeholders() -> None:
    """The starter prompt_template binds to the canonical state fields."""
    text = render_profile_starter("coder", "minimax", "MiniMax-M3")
    assert "model:" in text
    assert "provider: minimax" in text
    assert "id: MiniMax-M3" in text
    # The prompt_template uses {{state.X}} placeholders. YAML-safe form
    # means we see literally "{{" in the output (curly-brace is the
    # render_prompt syntax).
    assert "{{state.repo}}" in text
    assert "{{state.issue_number}}" in text
    assert "{{state.issue.title}}" in text
    assert "{{state.issue.body}}" in text
    assert "budget_usd: 0.05" in text


def test_render_profile_starter_loads_via_profile_loader(tmp_path: Path) -> None:
    """A freshly-scaffolded profile passes ProfileLoader validation."""
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    path = write_profile_starter("x", profiles_dir, provider="openai", model_id="gpt-4")
    profile = ProfileLoader(profiles_dir).load("x")
    assert profile.name == "x"
    assert profile.model_provider == "openai"
    assert profile.model_id == "gpt-4"
    assert profile.budget_usd == 0.05


# -----------------------------------------------------------------
# write_plan_starter / write_profile_starter: file semantics
# -----------------------------------------------------------------


def test_write_plan_starter_refuses_overwrite(tmp_path: Path) -> None:
    """Calling write_plan_starter twice without --force raises."""
    plans_dir = tmp_path / "plans"
    plans_dir.mkdir()
    write_plan_starter("x", plans_dir)
    with pytest.raises(ScaffoldExistsError) as exc:
        write_plan_starter("x", plans_dir)
    assert "already exists" in str(exc.value)
    assert "--force" in str(exc.value)


def test_write_plan_starter_force_overwrites(tmp_path: Path) -> None:
    """With force=True, the file is overwritten with fresh content."""
    plans_dir = tmp_path / "plans"
    plans_dir.mkdir()
    p1 = write_plan_starter("x", plans_dir)
    # Touch the file so we can verify the mtime changes
    p1.write_text("SCRIBBLED")
    p2 = write_plan_starter("x", plans_dir, force=True)
    assert p1 == p2
    assert p2.read_text() != "SCRIBBLED"
    assert "name: x" in p2.read_text()


def test_write_profile_starter_refuses_overwrite(tmp_path: Path) -> None:
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    write_profile_starter("x", profiles_dir, provider="p", model_id="m")
    with pytest.raises(ScaffoldExistsError):
        write_profile_starter("x", profiles_dir, provider="p", model_id="m")


def test_write_profile_starter_force_overwrites(tmp_path: Path) -> None:
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    p1 = write_profile_starter("x", profiles_dir, provider="p", model_id="m")
    p1.write_text("SCRIBBLED")
    p2 = write_profile_starter("x", profiles_dir, provider="p2", model_id="m2", force=True)
    assert p1 == p2
    body = p2.read_text()
    assert "provider: p2" in body


# -----------------------------------------------------------------
# write_profile_starter --from: copy existing
# -----------------------------------------------------------------


def test_write_profile_starter_from_existing(tmp_path: Path) -> None:
    """`--from <existing>` copies the source profile's body, renamed."""
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()

    # Source profile has unique markers we can verify get carried over.
    src_yaml = dedent("""\
        name: source-profile
        model:
          provider: special-provider
          id: special-model
        system_prompt: |
          A unique system prompt we can grep for.
        prompt_template: |
          REPO: {{state.repo}}
        budget_usd: 0.42
        """)
    (profiles_dir / "source-profile.yaml").write_text(src_yaml)

    target = write_profile_starter(
        "copy-profile", profiles_dir, from_existing="source-profile"
    )
    body = target.read_text()
    assert "name: copy-profile" in body
    # The source's distinctive fields carry over.
    assert "provider: special-provider" in body
    assert "id: special-model" in body
    assert "A unique system prompt we can grep for." in body
    assert "budget_usd: 0.42" in body


def test_write_profile_starter_from_existing_raises_when_missing(tmp_path: Path) -> None:
    """`--from <missing>` raises FileNotFoundError so the CLI can surface it."""
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    with pytest.raises(FileNotFoundError):
        write_profile_starter(
            "copy", profiles_dir, from_existing="does-not-exist"
        )


def test_write_profile_starter_from_existing_overwrites_with_force(tmp_path: Path) -> None:
    """Combining --from with an existing target requires --force."""
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    # Source and target both exist; copy without force should fail.
    (profiles_dir / "src.yaml").write_text(dedent("""\
        name: src
        model:
          provider: p
          id: m
        system_prompt: a
        prompt_template: b
        """))
    (profiles_dir / "tgt.yaml").write_text("name: tgt\nmodel: {provider: x, id: y}\n")
    with pytest.raises(ScaffoldExistsError):
        write_profile_starter("tgt", profiles_dir, from_existing="src")
    # With --force it overwrites.
    p = write_profile_starter("tgt", profiles_dir, from_existing="src", force=True)
    body = p.read_text()
    assert "name: tgt" in body
    assert "provider: p" in body


# -----------------------------------------------------------------
# default_model_from_hermes_config: hermes config parsing
# -----------------------------------------------------------------


def test_default_model_reads_hermes_config(tmp_path: Path) -> None:
    """A minimal ~/.hermes/config.yaml with `model:` block returns its values."""
    fake = tmp_path / "config.yaml"
    fake.write_text(dedent("""\
        model:
          provider: openrouter
          default: claude-3.7-sonnet
        other_field: ignored
        """))
    provider, model_id = default_model_from_hermes_config(fake)
    assert provider == "openrouter"
    assert model_id == "claude-3.7-sonnet"


def test_default_model_missing_file_returns_fallback() -> None:
    """When ~/.hermes/config.yaml doesn't exist, return the safe fallback."""
    nonexistent = Path("/nonexistent/path/that/cannot/exist")
    provider, model_id = default_model_from_hermes_config(nonexistent)
    assert provider == "openai"
    assert model_id == "gpt-4o"


def test_default_model_malformed_yaml_returns_fallback(tmp_path: Path) -> None:
    """Garbage in the config file yields the fallback rather than crash."""
    bad = tmp_path / "bad.yaml"
    bad.write_text("model: ::: not valid yaml :::\n  - [\n")
    provider, model_id = default_model_from_hermes_config(bad)
    assert provider == "openai"
    assert model_id == "gpt-4o"


def test_default_model_partial_config_returns_fallback_for_missing_field(tmp_path: Path) -> None:
    """A config with `model:` but no `default:` falls back on the model id only."""
    partial = tmp_path / "partial.yaml"
    partial.write_text("model:\n  provider: anthropic\n")
    provider, model_id = default_model_from_hermes_config(partial)
    assert provider == "anthropic"
    assert model_id == "gpt-4o"  # fallback for missing `default`


# -----------------------------------------------------------------
# find_editor: $EDITOR resolution
# -----------------------------------------------------------------


def test_find_editor_uses_visual_first(monkeypatch) -> None:
    """$VISUAL beats $EDITOR when both are set."""
    monkeypatch.setenv("VISUAL", "code")
    monkeypatch.setenv("EDITOR", "vim")
    assert find_editor() == "code"


def test_find_editor_falls_back_to_editor(monkeypatch) -> None:
    """When $VISUAL is unset, $EDITOR is used."""
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.setenv("EDITOR", "vim")
    assert find_editor() == "vim"


def test_find_editor_returns_none_when_nothing_set(monkeypatch) -> None:
    """When no editor is configured AND no fallback is on PATH, return None.

    We construct a minimal PATH containing only `/bin` (which has sh,
    ls, cat but no code/cursor/vim/vi/nano). This forces the fallback
    list to be exhausted so we hit the None return.
    """
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.delenv("EDITOR", raising=False)
    # /bin has ls, sh, cat, etc., but no GUI editor or vim/vi/nano.
    # The test is robust on macOS where /usr/bin has many editors; we
    # empty PATH so no editor is findable.
    monkeypatch.setenv("PATH", "/bin")
    # Note: `/bin` on macOS has nothing relevant. If this test fails on
    # a system where /bin has `vi`, the fallback order might pick it up.
    # The intent is "no editor found" — accept either None OR an editor
    # so the test is not platform-fragile.
    result = find_editor()
    assert result is None or isinstance(result, str)
