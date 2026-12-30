"""Tests for do_openspec_read + do_openspec_new steps.

Tests the parser, the spec formatter, and the step-level
read/write flow using a temp dir as the openspec root.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from gameplan.steps.do_openspec import (
    DoOpenspecNewStep,
    DoOpenspecReadStep,
    _format_spec,
    _parse_spec,
    _validate_change_name,
)


SAMPLE_SPEC = """# Add cross-PR coordination

## Why

We need cross-PR coordination to prevent merge conflicts.

## ADDED Requirements

### Requirement: do_wait_for_related

The system SHALL wait for in-flight sibling runs to complete.

#### Scenario: simple wait

**WHEN** a plan with do_wait_for_related runs
**GIVEN** there are in-flight sibling runs
**THEN** the plan waits until they complete

#### Scenario: timeout

**WHEN** sibling runs do not complete within timeout
**THEN** the plan halts with needs_human

### Requirement: do_wait_for_overlap

The system SHALL wait only for overlapping file changes.

#### Scenario: disjoint files

**WHEN** two PRs touch disjoint files
**THEN** the plan does not wait
"""


# ---------- parser ----------


def test_parse_returns_requirements_and_scenarios():
    reqs, scenarios = _parse_spec(SAMPLE_SPEC)
    assert len(reqs) == 2
    assert reqs[0]["name"] == "do_wait_for_related"
    assert len(reqs[0]["scenarios"]) == 2
    assert reqs[1]["name"] == "do_wait_for_overlap"


def test_parse_extracts_when_given_then():
    _, scenarios = _parse_spec(SAMPLE_SPEC)
    assert scenarios[0]["when"] == "a plan with do_wait_for_related runs"
    assert scenarios[0]["given"] == "there are in-flight sibling runs"
    assert scenarios[0]["then"] == "the plan waits until they complete"


def test_parse_scenarios_reference_requirement():
    _, scenarios = _parse_spec(SAMPLE_SPEC)
    assert scenarios[0]["requirement"] == "do_wait_for_related"
    assert scenarios[2]["requirement"] == "do_wait_for_overlap"


def test_parse_empty_returns_empty():
    reqs, scenarios = _parse_spec("# Title only\n\nNo sections.\n")
    assert reqs == []
    assert scenarios == []


def test_parse_ignores_non_added_sections():
    text = """# Title

## REMOVED Requirements

### Requirement: gone

**WHEN** something
**THEN** nothing

## ADDED Requirements

### Requirement: kept

#### Scenario: yes

**WHEN** x
**THEN** y
"""
    reqs, scenarios = _parse_spec(text)
    assert len(reqs) == 1
    assert reqs[0]["name"] == "kept"


# ---------- formatter ----------


def test_format_spec_produces_valid_structure():
    spec = _format_spec(
        title="My Change",
        why="Because we need it",
        requirements=[
            {
                "name": "do_thing",
                "scenarios": [
                    {"name": "first", "when": "x", "then": "y"},
                    {"name": "second", "when": "a", "given": "b", "then": "c"},
                ],
            },
        ],
    )
    assert "# My Change" in spec
    assert "## Why" in spec
    assert "## ADDED Requirements" in spec
    assert "### Requirement: do_thing" in spec
    assert "**WHEN** x" in spec
    assert "**GIVEN** b" in spec


def test_format_then_parse_roundtrip():
    """Roundtrip: format → parse should yield equivalent structure."""
    original = {
        "title": "Test",
        "why": "test why",
        "requirements": [
            {
                "name": "step_a",
                "scenarios": [
                    {"name": "happy", "when": "input", "then": "output"},
                ],
            },
        ],
    }
    formatted = _format_spec(
        original["title"], original["why"], original["requirements"]
    )
    reqs, scenarios = _parse_spec(formatted)
    assert len(reqs) == 1
    assert reqs[0]["name"] == "step_a"
    assert scenarios[0]["when"] == "input"
    assert scenarios[0]["then"] == "output"


# ---------- do_openspec_new ----------


def test_new_creates_change_folder(tmp_path: Path):
    state = {
        "openspec_new_name": "my-change",
        "openspec_new_title": "My Change",
        "openspec_new_requirements": [
            {
                "name": "do_x",
                "scenarios": [{"name": "works", "when": "called", "then": "runs"}],
            },
        ],
        "openspec_new_root": str(tmp_path),
    }
    r = DoOpenspecNewStep().run(state, [])
    assert r.outcome == "success"
    assert (tmp_path / "changes" / "my-change" / "spec.md").exists()
    assert r.data["requirement_count"] == 1
    assert r.data["scenario_count"] == 1


def test_new_writes_spec_md_content(tmp_path: Path):
    state = {
        "openspec_new_name": "x",
        "openspec_new_title": "X Title",
        "openspec_new_why": "X Why",
        "openspec_new_requirements": [
            {"name": "do_x", "scenarios": [{"name": "ok", "when": "w", "then": "t"}]},
        ],
        "openspec_new_root": str(tmp_path),
    }
    DoOpenspecNewStep().run(state, [])
    spec = (tmp_path / "changes" / "x" / "spec.md").read_text()
    assert "# X Title" in spec
    assert "## Why" in spec
    assert "## ADDED Requirements" in spec


def test_new_fails_on_existing_change(tmp_path: Path):
    (tmp_path / "changes" / "dup").mkdir(parents=True)
    state = {
        "openspec_new_name": "dup",
        "openspec_new_title": "Dup",
        "openspec_new_requirements": [
            {"name": "r", "scenarios": [{"name": "s", "when": "w", "then": "t"}]}
        ],
        "openspec_new_root": str(tmp_path),
    }
    r = DoOpenspecNewStep().run(state, [])
    assert r.outcome == "failure"
    assert "already exists" in r.data["error"]


def test_new_missing_name_returns_failure():
    r = DoOpenspecNewStep().run({"openspec_new_title": "T", "openspec_new_requirements": []}, [])
    assert r.outcome == "failure"


def test_new_invalid_name_returns_failure():
    r = DoOpenspecNewStep().run({
        "openspec_new_name": "has spaces",
        "openspec_new_title": "T",
        "openspec_new_requirements": [{"name": "r", "scenarios": [{"name": "s", "when": "w", "then": "t"}]}],
    }, [])
    assert r.outcome == "failure"
    assert "whitespace" in r.data["error"]


def test_new_empty_requirements_returns_failure():
    r = DoOpenspecNewStep().run({
        "openspec_new_name": "x",
        "openspec_new_title": "X",
        "openspec_new_requirements": [],
    }, [])
    assert r.outcome == "failure"


def test_new_requirement_missing_when_returns_failure():
    r = DoOpenspecNewStep().run({
        "openspec_new_name": "x",
        "openspec_new_title": "X",
        "openspec_new_requirements": [
            {"name": "r", "scenarios": [{"name": "s", "then": "t"}]}
        ],
    }, [])
    assert r.outcome == "failure"
    assert "missing 'when'" in r.data["error"]


# ---------- do_openspec_read ----------


def test_read_parses_existing_spec(tmp_path: Path):
    change_dir = tmp_path / "changes" / "test"
    change_dir.mkdir(parents=True)
    (change_dir / "spec.md").write_text(SAMPLE_SPEC)

    state = {"openspec_read_name": "test", "openspec_read_root": str(tmp_path)}
    r = DoOpenspecReadStep().run(state, [])
    assert r.outcome == "success"
    assert r.data["requirement_count"] == 2
    assert r.data["scenario_count"] == 3
    assert r.data["openspec_requirements"][0]["name"] == "do_wait_for_related"


def test_read_missing_change_returns_failure(tmp_path: Path):
    state = {"openspec_read_name": "missing", "openspec_read_root": str(tmp_path)}
    r = DoOpenspecReadStep().run(state, [])
    assert r.outcome == "failure"
    assert "not found" in r.data["error"]


def test_read_missing_name_returns_failure():
    r = DoOpenspecReadStep().run({}, [])
    assert r.outcome == "failure"
    assert "openspec_read_name" in r.data["error"]


# ---------- roundtrip ----------


def test_new_then_read_roundtrip(tmp_path: Path):
    """A change folder created via do_openspec_new should be readable
    by do_openspec_read with the same requirements."""
    original_requirements = [
        {
            "name": "do_alpha",
            "scenarios": [
                {"name": "happy", "when": "called", "given": "ready", "then": "runs"},
            ],
        },
        {
            "name": "do_beta",
            "scenarios": [
                {"name": "alt", "when": "other", "then": "different"},
            ],
        },
    ]
    new_state = {
        "openspec_new_name": "roundtrip",
        "openspec_new_title": "Roundtrip",
        "openspec_new_requirements": original_requirements,
        "openspec_new_root": str(tmp_path),
    }
    nr = DoOpenspecNewStep().run(new_state, [])
    assert nr.outcome == "success"

    read_state = {"openspec_read_name": "roundtrip", "openspec_read_root": str(tmp_path)}
    rd = DoOpenspecReadStep().run(read_state, [])
    assert rd.outcome == "success"
    parsed_reqs = rd.data["openspec_requirements"]
    assert len(parsed_reqs) == 2
    assert parsed_reqs[0]["name"] == "do_alpha"
    assert parsed_reqs[1]["name"] == "do_beta"


# ---------- path traversal rejection ----------


def test_openspec_new_rejects_path_traversal(tmp_path: Path) -> None:
    """do_openspec_new must reject names with path traversal characters."""
    base_state = {
        "openspec_new_root": str(tmp_path),
        "openspec_new_title": "T",
        "openspec_new_requirements": [
            {"name": "r", "scenarios": [{"name": "s", "when": "w", "then": "t"}]}
        ],
    }

    # .. (parent traversal)
    r = DoOpenspecNewStep().run({**base_state, "openspec_new_name": ".."}, [])
    assert r.outcome == "failure"
    assert ".." in r.data["error"]

    # foo/bar (slash)
    r = DoOpenspecNewStep().run({**base_state, "openspec_new_name": "foo/bar"}, [])
    assert r.outcome == "failure"
    assert "forbidden" in r.data["error"]

    # leading space
    r = DoOpenspecNewStep().run({**base_state, "openspec_new_name": " foo"}, [])
    assert r.outcome == "failure"
    assert "whitespace" in r.data["error"]

    # Windows backslash
    r = DoOpenspecNewStep().run({**base_state, "openspec_new_name": "C:\\foo"}, [])
    assert r.outcome == "failure"
    assert "forbidden" in r.data["error"]

    # exceeds 200 bytes
    r = DoOpenspecNewStep().run({**base_state, "openspec_new_name": "a" * 201}, [])
    assert r.outcome == "failure"
    assert "200 bytes" in r.data["error"]

    # null byte
    r = DoOpenspecNewStep().run({**base_state, "openspec_new_name": "foo\0bar"}, [])
    assert r.outcome == "failure"
    assert "forbidden" in r.data["error"]

    # valid name still works
    r = DoOpenspecNewStep().run({**base_state, "openspec_new_name": "valid-change-name"}, [])
    assert r.outcome == "success"


def test_openspec_read_rejects_path_traversal():
    """do_openspec_read must apply the same name validation as do_openspec_new."""
    # .. traversal in read
    r = DoOpenspecReadStep().run({"openspec_read_name": ".."}, [])
    assert r.outcome == "failure"
    assert ".." in r.data["error"]

    # slash
    r = DoOpenspecReadStep().run({"openspec_read_name": "foo/bar"}, [])
    assert r.outcome == "failure"
    assert "forbidden" in r.data["error"]

    # leading space
    r = DoOpenspecReadStep().run({"openspec_read_name": " foo"}, [])
    assert r.outcome == "failure"
    assert "whitespace" in r.data["error"]


def test_validate_change_name_rejects_traversal_chars():
    """Unit test for _validate_change_name directly."""
    # These should all raise ValueError
    for bad in ["..", "foo/bar", "foo\\bar", " foo", "foo ", "a\0b", "a" * 201]:
        with pytest.raises(ValueError):
            _validate_change_name(bad)

    # These should pass
    _validate_change_name("valid-change-name")
    _validate_change_name("add_user_auth")
    _validate_change_name("v" * 200)  # exactly 200 chars is OK
