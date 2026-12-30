"""Tests for gameplan.plan + gameplan.plan_loader."""

from __future__ import annotations

import pytest

from gameplan.plan import Gameplan, Step
from gameplan.plan_loader import DEFAULT_PLANS_DIR, PlanLoader, PlanNotFound


VALID_GAMEPLAN_YAML = """
name: example-default
description: Default example gameplan
steps:
  - id: fetch
    step: fetch_issue
    profiles: []
  - id: code
    step: do_attempt_fix
    profiles:
      - example-coder
      - example-coder-fallback
    retry_on: [parse_miss, infra_failure]
    max_attempts: 3
    timeout: 900
  - id: validate
    step: do_validate_fix
    profiles: [example-validator]
  - id: pr
    step: do_create_pr
    profiles: []
    defer: true
"""


# --- Gameplan ---

def test_step_from_yaml_parses_fields():
    data = {
        "id": "code", "step": "do_attempt_fix",
        "profiles": ["example-coder"],
        "retry_on": ["parse_miss"],
        "max_attempts": 3,
    }
    s = Step.from_yaml(data)
    assert s.id == "code"
    assert s.step == "do_attempt_fix"
    assert s.profiles == ["example-coder"]
    assert s.retry_on == ["parse_miss"]
    assert s.max_attempts == 3
    assert s.timeout == 900  # default
    assert s.defer is False


def test_step_from_yaml_uses_defaults():
    s = Step.from_yaml({"id": "x", "step": "y"})
    assert s.profiles == []
    assert s.retry_on == []
    assert s.max_attempts == 1
    assert s.timeout == 900
    assert s.defer is False


def test_step_from_yaml_non_dict_raises():
    with pytest.raises(ValueError):
        Step.from_yaml("not a dict")


def test_gameplan_from_yaml_parses_steps(tmp_path):
    p = tmp_path / "plan.yaml"
    p.write_text(VALID_GAMEPLAN_YAML)
    plan = Gameplan.from_yaml(p)
    assert plan.name == "example-default"
    assert plan.description == "Default example gameplan"
    assert len(plan.steps) == 4
    assert plan.steps[0].id == "fetch"
    assert plan.steps[1].id == "code"
    assert plan.steps[1].profiles == ["example-coder", "example-coder-fallback"]
    assert plan.steps[3].defer is True


def test_gameplan_from_yaml_non_dict_raises(tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text("- just a list\n")
    with pytest.raises(ValueError, match="must be a dict"):
        Gameplan.from_yaml(p)


def test_gameplan_validate_catches_missing_name(tmp_path):
    plan = Gameplan(name="")
    errors = plan.validate(set(), set())
    assert "name is required" in errors


def test_gameplan_validate_catches_empty_steps(tmp_path):
    plan = Gameplan(name="x", steps=[])
    errors = plan.validate(set(), set())
    assert "steps is empty" in errors


def test_gameplan_validate_catches_duplicate_ids():
    plan = Gameplan(name="x", steps=[
        Step(id="dup", step="s1"),
        Step(id="dup", step="s2"),
    ])
    errors = plan.validate({"s1", "s2"}, set())
    assert any("duplicate step id" in e for e in errors)


def test_gameplan_validate_catches_unregistered_step():
    plan = Gameplan(name="x", steps=[
        Step(id="a", step="unknown_step"),
    ])
    errors = plan.validate(set(), set())
    assert any("unregistered step" in e for e in errors)


def test_gameplan_validate_catches_unregistered_profile():
    plan = Gameplan(name="x", steps=[
        Step(id="a", step="s", profiles=["unknown_profile"]),
    ])
    errors = plan.validate({"s"}, set())
    assert any("unregistered profile" in e for e in errors)


def test_gameplan_validate_passes_when_all_resolved():
    plan = Gameplan(name="x", steps=[
        Step(id="a", step="s1", profiles=["p1"]),
        Step(id="b", step="s2"),
    ])
    errors = plan.validate({"s1", "s2"}, {"p1"})
    assert errors == []


def test_gameplan_validate_catches_max_attempts_lt_one():
    plan = Gameplan(name="x", steps=[
        Step(id="a", step="s", max_attempts=0),
    ])
    errors = plan.validate({"s"}, set())
    assert any("max_attempts must be" in e for e in errors)


def test_gameplan_validate_catches_timeout_lt_one():
    plan = Gameplan(name="x", steps=[
        Step(id="a", step="s", timeout=0),
    ])
    errors = plan.validate({"s"}, set())
    assert any("timeout must be" in e for e in errors)


def test_gameplan_step_by_id_found():
    plan = Gameplan(name="x", steps=[
        Step(id="alpha", step="s"),
        Step(id="beta", step="t"),
    ])
    assert plan.step_by_id("alpha").step == "s"
    assert plan.step_by_id("beta").step == "t"


def test_gameplan_step_by_id_not_found_returns_none():
    plan = Gameplan(name="x", steps=[Step(id="alpha", step="s")])
    assert plan.step_by_id("missing") is None


def test_gameplan_step_ids_returns_ordered_list():
    plan = Gameplan(name="x", steps=[
        Step(id="first", step="s"),
        Step(id="second", step="t"),
        Step(id="third", step="u"),
    ])
    assert plan.step_ids() == ["first", "second", "third"]


def test_to_yaml_round_trip(tmp_path):
    p = tmp_path / "plan.yaml"
    p.write_text(VALID_GAMEPLAN_YAML)
    original = Gameplan.from_yaml(p)
    p.write_text(original.to_yaml())
    restored = Gameplan.from_yaml(p)
    assert restored.name == original.name
    assert restored.description == original.description
    assert len(restored.steps) == len(original.steps)
    for a, b in zip(restored.steps, original.steps):
        assert a.id == b.id
        assert a.step == b.step
        assert a.profiles == b.profiles
        assert a.max_attempts == b.max_attempts
        assert a.timeout == b.timeout
        assert a.defer == b.defer


# --- PlanLoader ---

def test_plan_loader_load_returns_gameplan(tmp_plans_dir):
    p = tmp_plans_dir / "example.yaml"
    p.write_text(VALID_GAMEPLAN_YAML)
    loader = PlanLoader(tmp_plans_dir)
    plan = loader.load("example")
    assert plan.name == "example-default"


def test_plan_loader_load_missing_raises_not_found(tmp_plans_dir):
    loader = PlanLoader(tmp_plans_dir)
    with pytest.raises(PlanNotFound):
        loader.load("nonexistent")


def test_plan_loader_load_path_explicit(tmp_path):
    p = tmp_path / "my-plan.yaml"
    p.write_text(VALID_GAMEPLAN_YAML)
    loader = PlanLoader(tmp_path.parent)  # wrong dir on purpose
    plan = loader.load_path(p)
    assert plan.name == "example-default"


def test_plan_loader_list_names_sorted(tmp_plans_dir):
    (tmp_plans_dir / "z.yaml").write_text(VALID_GAMEPLAN_YAML)
    (tmp_plans_dir / "a.yaml").write_text(VALID_GAMEPLAN_YAML)
    (tmp_plans_dir / "m.yaml").write_text(VALID_GAMEPLAN_YAML)
    loader = PlanLoader(tmp_plans_dir)
    assert loader.list_names() == ["a", "m", "z"]


def test_plan_loader_save_round_trip(tmp_plans_dir):
    plan = Gameplan(
        name="my-plan",
        description="test plan",
        steps=[Step(id="a", step="fetch_issue")],
    )
    loader = PlanLoader(tmp_plans_dir)
    loader.save(plan)
    loaded = loader.load("my-plan")
    assert loaded.name == "my-plan"
    assert loaded.description == "test plan"
    assert loaded.steps[0].id == "a"
