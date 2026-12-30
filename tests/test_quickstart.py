"""Tests for gameplan.quickstart — issue #117.

`gameplan quickstart` scaffolds ~/.gameplan/{plans,profiles,worktrees,locks}
plus a starter plan and profile. Idempotent: re-running without --force
preserves existing files.

These tests use monkeypatch to point the quickstart module at a tmp
HOME so we don't touch the operator's real ~/.gameplan.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import gameplan.quickstart as qs


# -----------------------------------------------------------------
# Fixtures
# -----------------------------------------------------------------_


@pytest.fixture
def fake_gameplan_home(monkeypatch, tmp_path) -> Path:
    """Redirect all quickstart dirs to a tmp path."""
    plans = tmp_path / "plans"
    profiles = tmp_path / "profiles"
    worktrees = tmp_path / "worktrees"
    locks = tmp_path / "locks"
    monkeypatch.setattr(qs, "PLANS_DIR", plans)
    monkeypatch.setattr(qs, "PROFILES_DIR", profiles)
    monkeypatch.setattr(qs, "WORKTREES_DIR", worktrees)
    monkeypatch.setattr(qs, "LOCKS_DIR", locks)
    return tmp_path


# -----------------------------------------------------------------
# ensure_dirs
# -----------------------------------------------------------------_


def test_ensure_dirs_creates_all_subdirs(fake_gameplan_home) -> None:
    created = qs.ensure_dirs()
    assert len(created) == 4
    for d in (qs.PLANS_DIR, qs.PROFILES_DIR, qs.WORKTREES_DIR, qs.LOCKS_DIR):
        assert d.exists()
        assert d.is_dir()


def test_ensure_dirs_is_idempotent(fake_gameplan_home) -> None:
    qs.ensure_dirs()
    # Second call: nothing to create.
    created = qs.ensure_dirs()
    assert created == []


# -----------------------------------------------------------------
# Starter plan / profile
# -----------------------------------------------------------------_


def test_write_starter_plan_creates_yaml(fake_gameplan_home) -> None:
    qs.ensure_dirs()
    path, created = qs.write_starter_plan()
    assert created is True
    assert path.exists()
    # The starter YAML should have at least the expected keys.
    text = path.read_text()
    assert "name:" in text
    assert "steps:" in text


def test_write_starter_plan_is_idempotent(fake_gameplan_home) -> None:
    qs.ensure_dirs()
    qs.write_starter_plan()
    path, created = qs.write_starter_plan()  # second call
    assert created is False
    assert path.exists()


def test_write_starter_plan_force_overwrites(fake_gameplan_home) -> None:
    qs.ensure_dirs()
    qs.write_starter_plan()
    path, created = qs.write_starter_plan(force=True)
    assert created is True
    assert path.exists()


def test_write_starter_profile_creates_yaml(fake_gameplan_home) -> None:
    qs.ensure_dirs()
    path, created = qs.write_starter_profile()
    assert created is True
    assert path.exists()
    text = path.read_text()
    assert "model:" in text or "model_provider" in text


def test_write_starter_profile_is_idempotent(fake_gameplan_home) -> None:
    qs.ensure_dirs()
    qs.write_starter_profile()
    path, created = qs.write_starter_profile()
    assert created is False


def test_write_starter_profile_force_overwrites(fake_gameplan_home) -> None:
    qs.ensure_dirs()
    qs.write_starter_profile()
    path, created = qs.write_starter_profile(force=True)
    assert created is True


# -----------------------------------------------------------------
# run_quickstart (the orchestrator)
# -----------------------------------------------------------------_


def test_run_quickstart_creates_everything_fresh(fake_gameplan_home) -> None:
    dirs, plans, profiles = qs.run_quickstart()
    assert len(dirs) == 4
    assert len(plans) == 1
    assert len(profiles) == 1


def test_run_quickstart_is_idempotent_no_force(fake_gameplan_home) -> None:
    qs.run_quickstart()  # first run
    dirs, plans, profiles = qs.run_quickstart()  # second run
    # All dirs already exist, all files already exist.
    assert dirs == []
    assert plans == []
    assert profiles == []


def test_run_quickstart_force_overwrites_files(fake_gameplan_home) -> None:
    qs.run_quickstart()  # first run
    dirs, plans, profiles = qs.run_quickstart(force=True)  # force rewrite
    assert dirs == []  # dirs still don't need creating
    assert len(plans) == 1
    assert len(profiles) == 1


# -----------------------------------------------------------------
# next_steps_hint
# -----------------------------------------------------------------_


def test_next_steps_hint_mentions_editor(fake_gameplan_home) -> None:
    qs.ensure_dirs()
    hint = qs.next_steps_hint()
    assert "$EDITOR" in hint
    assert "starter-workflow.yaml" in hint
    assert "starter-profile.yaml" in hint


def test_next_steps_hint_includes_dry_run_command(fake_gameplan_home) -> None:
    qs.ensure_dirs()
    hint = qs.next_steps_hint()
    assert "gameplan run starter-workflow" in hint
    assert "--dry-run" in hint


# -----------------------------------------------------------------
# CLI plumbing
# -----------------------------------------------------------------_


def test_quickstart_is_a_top_level_subcommand() -> None:
    """`gameplan quickstart` lives at the top level (alongside `run`,
    `plan`, `profile`), not as a subcommand of another group."""
    from gameplan.cli import build_parser
    parser = build_parser()
    # Find the subparsers action.
    sub_actions = [
        a for a in parser._actions
        if hasattr(a, "choices") and a.choices is not None
    ]
    assert sub_actions
    choices = sub_actions[0].choices  # type: ignore[union-attr]
    assert choices is not None
    assert "quickstart" in choices
    # Verify it's a top-level command (no nested subparsers).
    qs_parser = choices["quickstart"]  # type: ignore[index]
    # The parser should NOT have subparsers of its own.
    nested = [a for a in qs_parser._actions
              if hasattr(a, "choices") and a.choices is not None]
    assert nested == [], "quickstart should not have nested subparsers"


def test_quickstart_help_lists_force_flag() -> None:
    from gameplan.cli import build_parser
    parser = build_parser()
    sub_actions = [
        a for a in parser._actions
        if hasattr(a, "choices") and a.choices is not None
    ]
    choices = sub_actions[0].choices  # type: ignore[union-attr]
    assert choices is not None
    qs_parser = choices["quickstart"]  # type: ignore[index]
    flag_actions = [a for a in qs_parser._actions if "--force" in (a.option_strings or [])]
    assert flag_actions
