"""Tests for gameplan.cli.cmd_profile_show — issue #114.

The previous `profile show` printed char counts for system_prompt and
prompt_template. The persona test surfaced that as RED-7: an operator
editing a profile wants to *see* what their prompts look like, not just
their length. These tests verify the actual contents render and that
truncation behaves the same way as `dry-run`.
"""

from __future__ import annotations

import io
from contextlib import redirect_stdout

import pytest

from gameplan.cli import build_parser
from gameplan.profile import Profile
from gameplan.profile_loader import ProfileLoader


# -----------------------------------------------------------------
# Fixtures
# -----------------------------------------------------------------_


@pytest.fixture
def short_profile(tmp_path) -> Profile:
    """A profile with short, easy-to-assert prompts."""
    p = Profile(
        name="short-profile",
        model_provider="minimax-oauth",
        model_id="MiniMax-M3",
        model_base_url=None,
        budget_usd=0.05,
        system_prompt="You are a senior engineer.",
        prompt_template="REPO: {state.repo}",
        parameters={},
        source_path=None,
    )
    (tmp_path / f"{p.name}.yaml").write_text(p.to_yaml())
    return p


@pytest.fixture
def long_profile(tmp_path) -> Profile:
    """A profile whose system_prompt exceeds 2000 chars."""
    p = Profile(
        name="long-profile",
        model_provider="minimax-oauth",
        model_id="MiniMax-M3",
        model_base_url=None,
        budget_usd=0.05,
        system_prompt="A" * 3000,  # > 2000 char limit
        prompt_template="REPO: {state.repo}",
        parameters={},
        source_path=None,
    )
    (tmp_path / f"{p.name}.yaml").write_text(p.to_yaml())
    return p


def _invoke(profile_name: str, profiles_dir) -> tuple[int, str]:
    parser = build_parser()
    ns = parser.parse_args(["profile", "show", "--profiles-dir", str(profiles_dir),
                             profile_name])
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = ns.handler(ns)
    return rc, buf.getvalue()


# -----------------------------------------------------------------
# Short-profile rendering
# -----------------------------------------------------------------_


def test_profile_show_renders_system_prompt_text(short_profile, tmp_path) -> None:
    rc, out = _invoke("short-profile", tmp_path)
    assert rc == 0
    assert "system_prompt:" in out
    assert "You are a senior engineer." in out
    # The previous shape printed "339 chars" — verify we no longer print that.
    assert "chars" not in out


def test_profile_show_renders_prompt_template_text(short_profile, tmp_path) -> None:
    rc, out = _invoke("short-profile", tmp_path)
    assert rc == 0
    assert "prompt_template:" in out
    assert "REPO: {state.repo}" in out


def test_profile_show_still_prints_metadata(short_profile, tmp_path) -> None:
    """Adding the prompt text shouldn't remove the existing fields."""
    rc, out = _invoke("short-profile", tmp_path)
    assert rc == 0
    assert "name: short-profile" in out
    assert "model.provider: minimax-oauth" in out
    assert "model.id: MiniMax-M3" in out
    assert "budget_usd: 0.05" in out


# -----------------------------------------------------------------
# Long-profile truncation
# -----------------------------------------------------------------_


def test_profile_show_truncates_long_system_prompt(long_profile, tmp_path) -> None:
    """system_prompt > 2000 chars gets truncated with a marker."""
    rc, out = _invoke("long-profile", tmp_path)
    assert rc == 0
    # The full 3000-char prompt is NOT printed verbatim.
    assert "A" * 3000 not in out
    # A truncation marker is shown.
    assert "more chars" in out
    # The operator is told how to see the rest.
    assert "profile edit" in out


def test_profile_show_truncation_keeps_first_2000_chars(long_profile, tmp_path) -> None:
    """The first 2000 chars of the prompt should still appear."""
    rc, out = _invoke("long-profile", tmp_path)
    assert rc == 0
    # First ~100 chars are clearly there.
    assert out.count("A") >= 2000


# -----------------------------------------------------------------
# Empty prompts
# -----------------------------------------------------------------_


def test_profile_show_handles_whitespace_only_prompts(tmp_path) -> None:
    """A profile with whitespace-only system_prompt renders cleanly.

    Real empty prompts can't load (the profile validator requires
    system_prompt and prompt_template to be non-empty strings), so we
    test with a single space instead. The renderer's empty-handling
    path is exercised by whitespace strings that strip to empty.
    """
    p = Profile(
        name="ws-profile",
        model_provider="minimax-oauth",
        model_id="MiniMax-M3",
        model_base_url=None,
        budget_usd=0.05,
        system_prompt="   ",  # whitespace only — non-empty per validator
        prompt_template="   ",
        parameters={},
        source_path=None,
    )
    (tmp_path / f"{p.name}.yaml").write_text(p.to_yaml())
    rc, out = _invoke("ws-profile", tmp_path)
    assert rc == 0
    # Whitespace-only prompts still render (they have content, just nothing useful).
    assert "system_prompt:" in out
    assert "prompt_template:" in out


# -----------------------------------------------------------------
# Errors
# -----------------------------------------------------------------_


def test_profile_show_missing_profile_exits_nonzero(tmp_path) -> None:
    """`profile show nope-not-here` exits non-zero (consistency with #112)."""
    rc, out = _invoke("nope-not-here", tmp_path)
    assert rc != 0
