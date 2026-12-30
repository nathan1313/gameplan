"""Tests for the do_attempt_fix step."""

from __future__ import annotations

import gameplan.steps  # noqa: F401  -- registers all steps via decorators
from gameplan.step import instantiate_step


def test_do_attempt_fix_step_instantiable():
    step = instantiate_step("do_attempt_fix")
    assert step.name == "do_attempt_fix"



def test_do_attempt_fix_moa_profile_name_single_profile(tmp_path, monkeypatch):
    """Single-profile run: profile_name == profile[0].name."""
    from gameplan.hermes import HermesResult
    from gameplan.profile import Profile
    from gameplan.steps._helpers.results import AttemptFixResult

    def fake_run_hermes_chat(*, profile, user_prompt, cwd, timeout):
        return HermesResult(outcome="fixed", summary="ok", branch="iacp/autofix-1")

    monkeypatch.setattr("gameplan.hermes.run_hermes_chat", fake_run_hermes_chat)

    # Two profiles, but only one is supplied.
    p1 = _write_profile(tmp_path, "example-coder", "x/y")
    step = instantiate_step("do_attempt_fix")
    result = step.run(
        state={"project": "example/project", "ticket_id": 1, "title": "t", "body": "b", "labels": []},
        profiles=[p1],
    )
    assert isinstance(result, AttemptFixResult)
    assert result.outcome == "success"
    assert result.profile_name == "example-coder"


def test_do_attempt_fix_moa_falls_through_on_parse_miss(tmp_path, monkeypatch):
    """Multi-profile: profile[0] parse_miss -> profile[1] fixed -> success, profile_name == profile[1].name."""
    from gameplan.hermes import HermesResult
    from gameplan.profile import Profile
    from gameplan.steps._helpers.results import AttemptFixResult

    call_log = []

    def fake_run_hermes_chat(*, profile, user_prompt, cwd, timeout):
        call_log.append(profile.name)
        if profile.name == "example-coder":
            return HermesResult(outcome="parse_miss", summary="couldn't parse")
        return HermesResult(outcome="fixed", summary="done", branch="iacp/autofix-1")

    monkeypatch.setattr("gameplan.hermes.run_hermes_chat", fake_run_hermes_chat)

    p1 = _write_profile(tmp_path, "example-coder", "x/y")
    p2 = _write_profile(tmp_path, "example-coder-k25", "x/y")
    step = instantiate_step("do_attempt_fix")
    result = step.run(
        state={"project": "example/project", "ticket_id": 1, "title": "t", "body": "b", "labels": []},
        profiles=[p1, p2],
    )
    assert isinstance(result, AttemptFixResult)
    assert result.outcome == "success"
    assert result.profile_name == "example-coder-k25"
    # Both profiles were attempted.
    assert call_log == ["example-coder", "example-coder-k25"]


def test_do_attempt_fix_moa_does_not_fall_through_on_cannot_fix(tmp_path, monkeypatch):
    """Multi-profile: profile[0] cannot-fix -> returns cannot-fix, no fallback."""
    from gameplan.hermes import HermesResult
    from gameplan.profile import Profile
    from gameplan.steps._helpers.results import AttemptFixResult

    call_log = []

    def fake_run_hermes_chat(*, profile, user_prompt, cwd, timeout):
        call_log.append(profile.name)
        return HermesResult(outcome="cannot-fix", summary="out of scope")

    monkeypatch.setattr("gameplan.hermes.run_hermes_chat", fake_run_hermes_chat)

    p1 = _write_profile(tmp_path, "example-coder", "x/y")
    p2 = _write_profile(tmp_path, "example-coder-k25", "x/y")
    step = instantiate_step("do_attempt_fix")
    result = step.run(
        state={"project": "example/project", "ticket_id": 1, "title": "t", "body": "b", "labels": []},
        profiles=[p1, p2],
    )
    assert isinstance(result, AttemptFixResult)
    assert result.outcome == "cannot-fix"
    assert result.profile_name == "example-coder"
    # Profile[1] was NOT tried.
    assert call_log == ["example-coder"]


def test_do_attempt_fix_moa_all_profiles_fall_through(tmp_path, monkeypatch):
    """Multi-profile: all profiles return infra-failure -> last result is returned."""
    from gameplan.hermes import HermesResult
    from gameplan.profile import Profile
    from gameplan.steps._helpers.results import AttemptFixResult

    def fake_run_hermes_chat(*, profile, user_prompt, cwd, timeout):
        return HermesResult(outcome="infra-failure", summary="rate limit")

    monkeypatch.setattr("gameplan.hermes.run_hermes_chat", fake_run_hermes_chat)

    p1 = _write_profile(tmp_path, "example-coder", "x/y")
    p2 = _write_profile(tmp_path, "example-coder-k25", "x/y")
    step = instantiate_step("do_attempt_fix")
    result = step.run(
        state={"project": "example/project", "ticket_id": 1, "title": "t", "body": "b", "labels": []},
        profiles=[p1, p2],
    )
    assert isinstance(result, AttemptFixResult)
    assert result.outcome == "infra-failure"
    # Last-attempted profile is recorded.
    assert result.profile_name == "example-coder-k25"


def _write_profile(tmp_path, name, model_id):
    """Helper: write a minimal profile YAML and return the loaded Profile."""
    p = tmp_path / f"{name}.yaml"
    p.write_text(
        f"name: {name}\n"
        f"model:\n"
        f"  provider: openrouter\n"
        f"  id: {model_id}\n"
        f"system_prompt: stub\n"
        f"prompt_template: |\n"
        f"  stub"
    )
    from gameplan.profile import Profile
    return Profile.from_yaml(p)



def test_do_attempt_fix_records_diff_on_success(tmp_path, monkeypatch):
    """Successful fix on a real worktree populates a non-empty diff."""
    import subprocess
    from pathlib import Path
    from gameplan.core.worktree import Worktree
    from gameplan.hermes import HermesResult
    from gameplan.steps._helpers.results import AttemptFixResult

    # Set up a real git repo + worktree with one commit. Create a
    # local origin/main ref so get_branch_diff's "git diff
    # origin/main...<branch>" works (production uses the real
    # origin remote; tests just need the ref to exist).
    project = tmp_path / "project"
    project.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(project)],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(project), "config", "user.email", "t@e"],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(project), "config", "user.name", "T"],
                   check=True, capture_output=True)
    (project / "README").write_text("init")
    subprocess.run(["git", "-C", str(project), "add", "README"],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(project), "commit", "-m", "init"],
                   check=True, capture_output=True)
    # Create a local origin/main ref pointing at HEAD so
    # get_branch_diff (which uses "origin/main...<branch>") works.
    main_sha = subprocess.run(
        ["git", "-C", str(project), "rev-parse", "main"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    subprocess.run(
        ["git", "-C", str(project), "update-ref", "refs/remotes/origin/main", main_sha],
        check=True, capture_output=True,
    )

    wt = Worktree(
        path=tmp_path / "wt", project_dir=project,
        ticket_id=42, run_id="abc123",
    )
    wt.create(base="main")
    (wt.path / "feature.txt").write_text("hello")
    subprocess.run(["git", "-C", str(wt.path), "add", "feature.txt"],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(wt.path), "commit", "-m", "add feature"],
                   check=True, capture_output=True)

    def fake_run_hermes_chat(*, profile, user_prompt, cwd, timeout):
        return HermesResult(outcome="fixed", summary="ok", branch=wt.branch)

    monkeypatch.setattr("gameplan.hermes.run_hermes_chat", fake_run_hermes_chat)

    profile_path = tmp_path / "p.yaml"
    profile_path.write_text(
        "name: p\n"
        "model:\n"
        "  provider: openrouter\n"
        "  id: x/y\n"
        "system_prompt: stub\n"
        "prompt_template: |\n"
        "  stub"
    )
    from gameplan.profile import Profile
    profile = Profile.from_yaml(profile_path)
    step = instantiate_step("do_attempt_fix")
    state = {
        "project": "x/y", "ticket_id": 1, "title": "t", "body": "b", "labels": [],
        "worktree_path": str(wt.path),
    }
    result = step.run(state=state, profiles=[profile])
    assert isinstance(result, AttemptFixResult)
    assert result.outcome == "success"
    assert result.diff  # non-empty
    assert "feature.txt" in result.diff
    assert "hello" in result.diff

    wt.remove(force=True)




def test_do_attempt_fix_empty_diff_on_already_fixed(tmp_path, monkeypatch):
    """already-fixed outcome -> empty diff + is_on_main=True."""
    from gameplan.hermes import HermesResult
    from gameplan.steps._helpers.results import AttemptFixResult

    def fake_run_hermes_chat(*, profile, user_prompt, cwd, timeout):
        return HermesResult(outcome="already-fixed", summary="on main", branch="iacp/autofix-99-abcdef")

    monkeypatch.setattr("gameplan.hermes.run_hermes_chat", fake_run_hermes_chat)

    profile_path = tmp_path / "p.yaml"
    profile_path.write_text(
        "name: p\n"
        "model:\n"
        "  provider: openrouter\n"
        "  id: x/y\n"
        "system_prompt: stub\n"
        "prompt_template: |\n"
        "  stub"
    )
    from gameplan.profile import Profile
    profile = Profile.from_yaml(profile_path)
    step = instantiate_step("do_attempt_fix")
    state = {
        "project": "x/y", "ticket_id": 1, "title": "t", "body": "b", "labels": [],
        "worktree_path": str(tmp_path),  # any path; diff capture skips on already-fixed
    }
    result = step.run(state=state, profiles=[profile])
    assert isinstance(result, AttemptFixResult)
    assert result.outcome == "discovered-on-main"
    assert result.is_on_main is True
    assert result.diff == ""


def test_do_attempt_fix_no_diff_when_no_worktree(tmp_path, monkeypatch):
    """No worktree in state -> diff stays empty (no diff to capture)."""
    from gameplan.hermes import HermesResult
    from gameplan.steps._helpers.results import AttemptFixResult

    def fake_run_hermes_chat(*, profile, user_prompt, cwd, timeout):
        return HermesResult(outcome="fixed", summary="ok", branch="iacp/autofix-99-abcdef")

    monkeypatch.setattr("gameplan.hermes.run_hermes_chat", fake_run_hermes_chat)

    profile_path = tmp_path / "p.yaml"
    profile_path.write_text(
        "name: p\n"
        "model:\n"
        "  provider: openrouter\n"
        "  id: x/y\n"
        "system_prompt: stub\n"
        "prompt_template: |\n"
        "  stub"
    )
    from gameplan.profile import Profile
    profile = Profile.from_yaml(profile_path)
    step = instantiate_step("do_attempt_fix")
    # Note: no worktree_path in state.
    state = {"project": "x/y", "ticket_id": 1, "title": "t", "body": "b", "labels": []}
    result = step.run(state=state, profiles=[profile])
    assert result.outcome == "success"
    assert result.diff == ""


def test_runner_carries_forward_diff(tmp_path):
    """_carry_forward in src/gameplan/runner.py includes 'diff' for downstream steps."""
    from gameplan.runner import Runner

    # The runner's _carry_forward is an instance method. We assert the
    # contract via the literal: 'diff' is in the keys iterated.
    import inspect
    src = inspect.getsource(Runner._carry_forward)
    assert "'diff'" in src or '"diff"' in src, "diff not in _carry_forward keys"


# Parametric mapping test per OpenSpec `outcome-gate`.
# hermes-outcome -> expected-step-outcome, per spec table.
_ATTEMPT_FIX_MAPPING = [
    ("fixed",          "success"),
    ("already-fixed",  "discovered-on-main"),
    ("cannot-fix",     "cannot-fix"),
    ("needs-human",    "needs-human"),
    ("needs_human",    "needs-human"),
    ("infra-failure",  "infra-failure"),
    # Unknown values pass through unchanged.
    ("something-new",  "something-new"),
]


def test_do_attempt_fix_outcome_mapping(tmp_path, monkeypatch):
    """Each hermes outcome is mapped to the expected step-result outcome."""
    from gameplan.hermes import HermesResult
    from gameplan.profile import Profile
    from gameplan.steps._helpers.results import AttemptFixResult

    # Stub run_hermes_chat so the test doesn't shell out.
    seen = {}

    def fake_run_hermes_chat(*, profile, user_prompt, cwd, timeout):
        seen["user_prompt"] = user_prompt
        # The hermes outcome to return is driven by the test param via monkeypatch.
        return HermesResult(
            outcome=seen["_outcome"],
            summary="stub",
        )

    monkeypatch.setattr("gameplan.hermes.run_hermes_chat", fake_run_hermes_chat)
    # Minimal profile so render_prompt doesn't choke.
    profile_path = tmp_path / "p.yaml"
    profile_path.write_text(
        "name: x\n"
        "model:\n"
        "  provider: openrouter\n"
        "  id: x/y\n"
        "system_prompt: stub\n"
        "prompt_template: |\n"
        "  stub"
    )
    profile = Profile.from_yaml(profile_path)
    step = instantiate_step("do_attempt_fix")

    state = {"project": "x/y", "ticket_id": 1, "title": "t", "body": "b", "labels": []}
    for hermes_out, expected in _ATTEMPT_FIX_MAPPING:
        seen["_outcome"] = hermes_out
        result = step.run(state=state, profiles=[profile])
        assert isinstance(result, AttemptFixResult)
        assert result.outcome == expected, (
            f"hermes {hermes_out!r} -> expected {expected!r}, got {result.outcome!r}"
        )
        # discovered-on-main implies is_on_main=True.
        if expected == "discovered-on-main":
            assert result.is_on_main is True
        else:
            assert result.is_on_main is False
