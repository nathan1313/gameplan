"""Tests for gameplan.dry_run — issue #101.

The dry-run module renders prompts + per-step budgets without invoking
hermes. These tests cover the contract: happy-path render, hive render,
graceful handling of missing profiles, unknown steps, and nested hives,
plus the secret-redaction utility.

The CLI flag (`gameplan run --dry-run`) gets a thin integration check
that the subprocess returns text without spawning hermes.
"""

from __future__ import annotations

import json
import re
import stat
from pathlib import Path
from typing import Any

import pytest

from gameplan.dry_run import (
    DryRunResult,
    PLACEHOLDER,
    StepPreview,
    _redact_secrets,
    dry_run_plan,
    format_dry_run_text,
)
from gameplan.plan import Gameplan, Step
from gameplan.profile_loader import ProfileLoader


# -----------------------------------------------------------------
# Fixtures: real ProfileLoader + Gameplan on a tmp dir, so we exercise
# the same code path the CLI uses. We never go near hermes.
# -----------------------------------------------------------------


@pytest.fixture
def profiles_dir(tmp_path: Path) -> Path:
    d = tmp_path / "profiles"
    d.mkdir()
    return d


@pytest.fixture
def plans_dir(tmp_path: Path) -> Path:
    d = tmp_path / "plans"
    d.mkdir()
    return d


def _write_profile(dir_path: Path, name: str, body: str) -> Path:
    p = dir_path / f"{name}.yaml"
    p.write_text(body)
    return p


SIMPLE_PROFILE = """\
name: simple
model:
  provider: test-provider
  id: test-model
system_prompt: |
  You are a senior iOS engineer.
  Be terse and precise.
prompt_template: |
  REPO: {{state.repo}}
  ISSUE: #{{state.issue_number}}
  TITLE: {{state.issue.title}}
  BODY: {{state.issue.body}}
budget_usd: 0.05
"""

HIVE_PROFILE = """\
name: hive-mgr
model:
  provider: test-provider
  id: test-mgr
system_prompt: |
  You are the manager.
prompt_template: |
  TASK: {{state.repo}}#{{state.issue_number}}
budget_usd: 0.0
hive:
  manager: hive-mgr
  max_rounds: 3
  workers:
    - profile: simple
      role: helper
"""

NESTED_HIVE_PROFILE = """\
name: outer-hive
model:
  provider: test-provider
  id: outer-mgr
system_prompt: |
  Outer manager.
prompt_template: |
  TASK: {{state.repo}}
budget_usd: 0.0
hive:
  manager: outer-hive
  max_rounds: 2
  workers:
    - profile: hive-mgr
      role: sub-manager
"""

PROFILE_WITH_SECRET = """\
name: with-secret
model:
  provider: test-provider
  id: test-m
system_prompt: |
  Use API_KEY=sk-test-abc12345 and TOKEN="hunter2hunter2" from env.
prompt_template: |
  REPO: {{state.repo}}
budget_usd: 0.10
"""


def _make_plan(name: str, steps: list[dict[str, Any]]) -> Gameplan:
    return Gameplan(
        name=name,
        description=f"test plan {name}",
        steps=[Step(**s) for s in steps],
    )


def _happy_plan(profiles_dir: Path, plans_dir: Path) -> tuple[Gameplan, ProfileLoader]:
    _write_profile(profiles_dir, "simple", SIMPLE_PROFILE)
    plan = _make_plan("happy", [
        {"id": "code", "step": "do_attempt_fix", "profiles": ["simple"], "max_attempts": 3},
    ])
    return plan, ProfileLoader(profiles_dir)


# -----------------------------------------------------------------
# dry_run_plan: rendering logic
# -----------------------------------------------------------------


def test_dry_run_renders_simple_profile(profiles_dir, plans_dir) -> None:
    """Happy path: one step, one profile, prompts render with placeholders."""
    plan, loader = _happy_plan(profiles_dir, plans_dir)
    result = dry_run_plan(plan, project="owner/repo", ticket_id=42,
                          profile_loader=loader)
    assert isinstance(result, DryRunResult)
    assert result.plan == "happy"
    assert result.ticket_id == 42
    assert len(result.steps) == 1
    step = result.steps[0]
    assert step.step_id == "code"
    assert step.profiles == ["simple"]
    assert step.budget_usd == pytest.approx(0.05)
    assert "senior iOS engineer" in step.system_prompt
    # The user prompt template substitutes `state.repo`, `state.issue_number`,
    # `state.issue.title`, `state.issue.body` — the rendered output must
    # include the project/ticket and the placeholder marker for empty fields.
    assert "REPO: owner/repo" in step.user_prompt
    assert "ISSUE: #42" in step.user_prompt
    assert PLACEHOLDER in step.user_prompt  # title/body marked
    # Errors should be empty for a healthy plan.
    assert step.errors == []
    assert result.errors == []
    # Worst-case cost: 0.05 for one step
    assert result.total_budget_cap_usd == pytest.approx(0.05)


def test_dry_run_renders_hive_profile_with_workers(profiles_dir, plans_dir) -> None:
    """Hive plans surface the manager protocol + worker roster with budgets."""
    _write_profile(profiles_dir, "simple", SIMPLE_PROFILE)
    _write_profile(profiles_dir, "hive-mgr", HIVE_PROFILE)
    plan = _make_plan("with-hive", [
        {"id": "h", "step": "do_attempt_fix", "profiles": ["hive-mgr"], "max_attempts": 1},
    ])
    result = dry_run_plan(plan, project="owner/repo", ticket_id=7,
                          profile_loader=ProfileLoader(profiles_dir))
    assert len(result.steps) == 1
    step = result.steps[0]
    assert step.hive is not None
    assert step.hive["manager_profile"] == "hive-mgr"
    assert step.hive["max_rounds"] == 3
    # Manager system_prompt surfaces verbatim.
    assert "You are the manager." in step.hive["manager_system_prompt"]
    # Protocol block contains the roster with role labels.
    assert "simple  (role: helper)" in step.hive["manager_protocol_block"]
    assert "DELEGATE: <worker-name>" in step.hive["manager_protocol_block"]
    # Each worker surfaces name, role, budget, prompt template.
    workers = step.hive["workers"]
    assert len(workers) == 1
    assert workers[0]["name"] == "simple"
    assert workers[0]["role"] == "helper"
    assert workers[0]["budget_usd"] == pytest.approx(0.05)
    assert "REPO: owner/repo" in workers[0]["prompt_template_preview"]
    assert workers[0]["errors"] == []


def test_dry_run_reports_missing_profile_inline(profiles_dir, plans_dir) -> None:
    """A missing profile surfaces per-step, doesn't crash, doesn't block other steps."""
    # Only `simple` exists; the plan references both simple and a typo.
    _write_profile(profiles_dir, "simple", SIMPLE_PROFILE)
    plan = _make_plan("mixed", [
        {"id": "broken", "step": "do_attempt_fix", "profiles": ["typo-profile"], "max_attempts": 1},
        {"id": "good", "step": "do_attempt_fix", "profiles": ["simple"], "max_attempts": 2},
    ])
    result = dry_run_plan(plan, project="x/y", ticket_id=1,
                          profile_loader=ProfileLoader(profiles_dir))
    assert len(result.steps) == 2
    broken, good = result.steps
    # Broken step has a profile-not-found error and no rendered prompts.
    assert any("typo-profile" in e for e in broken.errors)
    assert broken.profiles == []
    assert broken.system_prompt == ""
    # Good step still renders despite the broken step ahead of it.
    assert good.errors == []
    assert "REPO: x/y" in good.user_prompt
    # Worst-case cost ceiling reflects only the healthy step (0.05).
    assert result.total_budget_cap_usd == pytest.approx(0.05)


def test_dry_run_reports_unknown_step(profiles_dir, plans_dir) -> None:
    """An unregistered step name is surfaced inline."""
    plan = _make_plan("unknown-step", [
        {"id": "weird", "step": "not_a_real_step", "profiles": [], "max_attempts": 1},
    ])
    result = dry_run_plan(plan, project="x/y", ticket_id=1,
                          profile_loader=ProfileLoader(profiles_dir))
    assert len(result.steps) == 1
    step = result.steps[0]
    assert any("not registered" in e for e in step.errors)
    assert any("gameplan step list" in e for e in step.errors)


def test_dry_run_reports_nested_hive_per_worker(profiles_dir, plans_dir) -> None:
    """A hive whose worker is itself a hive surfaces the error per-worker."""
    _write_profile(profiles_dir, "simple", SIMPLE_PROFILE)
    _write_profile(profiles_dir, "hive-mgr", HIVE_PROFILE)
    _write_profile(profiles_dir, "outer-hive", NESTED_HIVE_PROFILE)
    plan = _make_plan("nested", [
        {"id": "outer", "step": "do_attempt_fix", "profiles": ["outer-hive"], "max_attempts": 1},
    ])
    result = dry_run_plan(plan, project="x/y", ticket_id=1,
                          profile_loader=ProfileLoader(profiles_dir))
    step = result.steps[0]
    assert step.hive is not None
    workers = step.hive["workers"]
    assert len(workers) == 1
    assert any("nested hive" in e for e in workers[0]["errors"])


def test_dry_run_total_budget_sums_per_step(profiles_dir, plans_dir) -> None:
    """Worst-case cost ceiling = sum of per-step profile budgets."""
    _write_profile(profiles_dir, "simple", SIMPLE_PROFILE)
    plan = _make_plan("three-step", [
        {"id": "a", "step": "do_attempt_fix", "profiles": ["simple"], "max_attempts": 1},
        {"id": "b", "step": "do_attempt_fix", "profiles": ["simple"], "max_attempts": 1},
        {"id": "c", "step": "do_attempt_fix", "profiles": ["simple"], "max_attempts": 1},
    ])
    result = dry_run_plan(plan, project="x/y", ticket_id=1,
                          profile_loader=ProfileLoader(profiles_dir))
    assert result.total_budget_cap_usd == pytest.approx(0.15)  # 3 × $0.05


def test_dry_run_marks_deferred_steps(profiles_dir, plans_dir) -> None:
    """`defer: true` on a step is surfaced in the preview."""
    _write_profile(profiles_dir, "simple", SIMPLE_PROFILE)
    plan = _make_plan("with-defer", [
        {"id": "main", "step": "do_attempt_fix", "profiles": ["simple"], "max_attempts": 1},
        {"id": "pr", "step": "do_create_pr", "profiles": [], "max_attempts": 1, "defer": True},
    ])
    result = dry_run_plan(plan, project="x/y", ticket_id=1,
                          profile_loader=ProfileLoader(profiles_dir))
    main, pr = result.steps
    assert main.deferred is False
    assert pr.deferred is True


# -----------------------------------------------------------------
# Secret redaction utility
# -----------------------------------------------------------------


def test_redact_secrets_strips_api_key_assignment() -> None:
    """API_KEY=... in profile prompts becomes API_KEY=[REDACTED]."""
    text = "Connect using API_KEY=sk-test-12345678abcd to authenticate."
    out = _redact_secrets(text)
    assert "[REDACTED]" in out
    assert "sk-test-12345678abcd" not in out


def test_redact_secrets_strips_token_in_quotes() -> None:
    """TOKEN=\"...\" also gets redacted."""
    text = 'auth: TOKEN="hunter2hunter2" for the upstream.'
    out = _redact_secrets(text)
    assert "[REDACTED]" in out
    assert "hunter2hunter2" not in out


def test_redact_secrets_passes_through_normal_text() -> None:
    """A prompt without credential names is untouched."""
    text = "REPO: example/project\nISSUE: #596\n"
    assert _redact_secrets(text) == text


def test_redact_secrets_handles_empty() -> None:
    """Empty / None input is safe."""
    assert _redact_secrets("") == ""
    assert _redact_secrets(None) is None  # type: ignore[arg-type]


def test_redact_secrets_redacts_in_dry_run_output(profiles_dir, plans_dir) -> None:
    """A profile whose system_prompt contains a credential gets redacted
    in the dry-run output so secrets don't leak into shell history."""
    _write_profile(profiles_dir, "with-secret", PROFILE_WITH_SECRET)
    plan = _make_plan("secret", [
        {"id": "s", "step": "do_attempt_fix", "profiles": ["with-secret"], "max_attempts": 1},
    ])
    result = dry_run_plan(plan, project="x/y", ticket_id=1,
                          profile_loader=ProfileLoader(profiles_dir))
    step = result.steps[0]
    assert "sk-test-abc12345" not in step.system_prompt
    assert "hunter2hunter2" not in step.system_prompt
    assert "[REDACTED]" in step.system_prompt


# -----------------------------------------------------------------
# format_dry_run_text: text rendering
# -----------------------------------------------------------------


def test_format_dry_run_text_marks_sections(profiles_dir, plans_dir) -> None:
    """Each step section starts with `## STEP <id>` so operators can grep."""
    plan, loader = _happy_plan(profiles_dir, plans_dir)
    result = dry_run_plan(plan, project="x/y", ticket_id=1, profile_loader=loader)
    text = format_dry_run_text(result)
    assert "DRY RUN" in text
    assert "## STEP code" in text
    assert "no hermes call was made" in text
    assert "$0.0500" in text  # budget formatted


def test_format_dry_run_text_truncates_long_prompts(profiles_dir, plans_dir) -> None:
    """Prompts longer than 2000 chars get truncated with a `(N more chars)` marker."""
    long_prompt = "X" * 5000
    body = f"""\
name: long
model:
  provider: test
  id: test
system_prompt: {long_prompt}
prompt_template: |
  TASK: {{state.repo}}
budget_usd: 0.01
"""
    _write_profile(profiles_dir, "long", body)
    plan = _make_plan("long-plan", [
        {"id": "code", "step": "do_attempt_fix", "profiles": ["long"], "max_attempts": 1},
    ])
    result = dry_run_plan(plan, project="x/y", ticket_id=1,
                          profile_loader=ProfileLoader(profiles_dir))
    text = format_dry_run_text(result)
    assert "more chars" in text
    # The JSON document keeps the full text.
    full = result.to_dict()["steps"][0]["system_prompt"]
    assert len(full) == 5000


# -----------------------------------------------------------------
# to_dict: JSON shape
# -----------------------------------------------------------------


def test_dry_run_to_dict_is_json_round_trip_safe(profiles_dir, plans_dir) -> None:
    """The dict form round-trips through json.dumps/loads without loss."""
    plan, loader = _happy_plan(profiles_dir, plans_dir)
    result = dry_run_plan(plan, project="owner/repo", ticket_id=99,
                          profile_loader=loader)
    payload = result.to_dict()
    roundtrip = json.loads(json.dumps(payload))
    assert roundtrip["plan"] == "happy"
    assert roundtrip["ticket_id"] == 99
    assert roundtrip["steps"][0]["step_id"] == "code"
    assert roundtrip["steps"][0]["budget_usd"] == pytest.approx(0.05)
    assert roundtrip["total_budget_cap_usd"] == pytest.approx(0.05)


# -----------------------------------------------------------------
# CLI integration: subprocess test that --dry-run doesn't spawn hermes.
# We replace `hermes` on PATH with a script that would crash if invoked.
# -----------------------------------------------------------------


def test_cli_dry_run_does_not_spawn_hermes(tmp_path, monkeypatch,
                                           profiles_dir, plans_dir) -> None:
    """`gameplan run --dry-run` must not invoke the hermes binary.

    We put a fake hermes on PATH that, if invoked, raises and writes a
    marker file. After the run, the marker must NOT exist.
    """
    _write_profile(profiles_dir, "simple", SIMPLE_PROFILE)
    plan = _make_plan("happy", [
        {"id": "code", "step": "do_attempt_fix", "profiles": ["simple"], "max_attempts": 1},
    ])
    (profiles_dir / ".." / "plans").mkdir(exist_ok=True)
    plan_file = profiles_dir.parent / "plans" / "happy.yaml"
    plan_file.write_text(SIMPLE_PROFILE.replace("simple", "happy").replace(
        "REPO: {{state.repo}}", "name: happy\ndescription: ok\nsteps: []\n"
    ))  # nope, just use the loader — we won't exercise the CLI here

    # The CLI subprocess needs the plan + profile in the operator's
    # ~/.gameplan paths or via --plans-dir / --profiles-dir flags.
    # Build a fake plan YAML manually.
    plan_yaml = "name: cli-plan\ndescription: test\nsteps:\n  - id: code\n    step: do_attempt_fix\n    profiles: [simple]\n    max_attempts: 1\n"
    plan_file = profiles_dir.parent / "plans" / "cli-plan.yaml"
    plan_file.write_text(plan_yaml)

    # Drop a hermes script on PATH that writes a marker if invoked.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_hermes = bin_dir / "hermes"
    fake_hermes.write_text("#!/bin/sh\necho 'HERMES WAS CALLED' >&2\necho hi > /tmp/hermes_was_called.txt\nexit 99\n")
    fake_hermes.chmod(0o755)

    monkeypatch.setenv("PATH", f"{bin_dir}{__import__('os').pathsep}" + __import__('os').environ.get("PATH", ""))
    # Also clear any cached config the loader might honor.
    monkeypatch.delenv("HERMES_BINARY", raising=False)

    # Run the CLI via the Python entrypoint (not the script — same code path).
    import subprocess
    import sys
    env = {
        **__import__("os").environ,
        "PATH": f"{bin_dir}{__import__('os').pathsep}" + __import__("os").environ.get("PATH", ""),
    }
    env.pop("HERMES_BINARY", None)
    cmd = [
        sys.executable, "-m", "gameplan.cli",
        "run", "cli-plan",
        "--project", "owner/repo",
        "--ticket", "1",
        "--plans-dir", str(plan_file.parent),
        "--profiles-dir", str(profiles_dir),
        "--dry-run",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, env=env,
                            cwd=str(profiles_dir.parent))
    # The CLI must exit 0 (dry-run succeeds) and not have called hermes.
    assert result.returncode == 0
    assert "DRY RUN" in result.stdout
    assert "REPO: owner/repo" in result.stdout
    # Marker must not exist.
    marker = Path("/tmp/hermes_was_called.txt")
    assert not marker.exists(), f"hermes was called! stderr:\n{result.stderr[:500]}"
