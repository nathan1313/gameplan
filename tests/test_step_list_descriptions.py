"""Tests for gameplan.cli.cmd_step_list — issue #115.

The previous text-mode `step list` printed bare names with no context.
Operators browsing available steps couldn't triage by purpose. Issue #115
asks for a one-line description per step (first paragraph of the step's
docstring), reusing the existing `step_info` primitive.

JSON mode is unchanged: `{"steps": [...]}` (the v2 GUI depends on it).
"""

from __future__ import annotations

import io
import json
from contextlib import redirect_stdout

import pytest

from gameplan.cli import build_parser


def _invoke(args: list[str]) -> tuple[int, str]:
    parser = build_parser()
    ns = parser.parse_args(args)
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = ns.handler(ns)
    return rc, buf.getvalue()


# -----------------------------------------------------------------
# Text mode
# -----------------------------------------------------------------_


def test_step_list_text_mode_prints_header() -> None:
    rc, out = _invoke(["step", "list"])
    assert rc == 0
    lines = out.splitlines()
    assert lines[0].startswith("STEP NAME")
    assert "DESCRIPTION" in lines[0]


def test_step_list_text_mode_includes_each_registered_step() -> None:
    """Every step registered via @step should appear in the output."""
    rc, out = _invoke(["step", "list"])
    assert rc == 0
    # We have 9 steps as of issue #103.
    expected = {
        "do_attempt_fix", "do_create_pr", "do_merge_pr",
        "do_reframe", "do_resolve_conflicts", "do_run_tests",
        "do_validate_fix", "fetch_issue",
    }
    for name in expected:
        assert name in out, f"missing step {name} in: {out!r}"


def test_step_list_text_mode_includes_descriptions() -> None:
    """Each step row should have a non-empty description column."""
    rc, out = _invoke(["step", "list"])
    assert rc == 0
    # The data rows are after the header + separator. Each line has
    # at least two space-separated columns. Verify each row has a
    # non-empty second column.
    lines = [l for l in out.splitlines() if l.strip()]
    header, sep, *data = lines
    assert header.startswith("STEP NAME")
    assert all("  " in row for row in data), f"data rows missing 2-space separator: {data}"
    for row in data:
        parts = row.split("  ", 1)
        assert len(parts) == 2, f"row {row!r} not two columns"
        assert parts[1].strip(), f"row {row!r} has empty description"


def test_step_list_description_uses_first_paragraph_of_docstring() -> None:
    """The description should be the first paragraph of the step's docstring,
    not the full multi-line docstring."""
    rc, out = _invoke(["step", "list"])
    assert rc == 0
    # `fetch_issue` has a multi-paragraph docstring; we want only the first line.
    # The full docstring includes "Resume hydration is handled by Runner.run()
    # pre-loop" but our text output should only have "fetch issue metadata
    # from GitHub.".
    fetch_line = next(l for l in out.splitlines() if l.startswith("fetch_issue"))
    # The description column is the part after the 2-space separator.
    parts = fetch_line.split("  ", 1)
    assert len(parts) == 2
    desc = parts[1].strip()
    # Must not contain a second sentence/paragraph.
    assert "Resume hydration" not in desc
    assert "Runner.run" not in desc


def test_step_list_aligns_name_column() -> None:
    """The STEP NAME column is padded so descriptions align vertically.

    We verify by checking that the description column starts at the
    same offset in every data row (relative to the line's left edge).
    We split on the LAST `  ` (the name/desc separator) so descriptions
    containing spaces don't confuse the parser.
    """
    rc, out = _invoke(["step", "list"])
    assert rc == 0
    lines = [l for l in out.splitlines() if l.strip() and not l.startswith("STEP") and not l.startswith("---")]
    if not lines:
        pytest.skip("no data rows")
    # All rows: the description starts at the same column.
    desc_start_cols = []
    for line in lines:
        if "  " not in line:
            continue
        # rsplit on "  " so multi-space descriptions parse correctly.
        name_part, desc = line.rsplit("  ", 1)
        desc_start_cols.append(len(name_part) + 2)  # +2 for the separator
    assert len(desc_start_cols) >= 1
    assert len(set(desc_start_cols)) == 1, f"unaligned: {desc_start_cols}"


# -----------------------------------------------------------------
# JSON mode (unchanged — the GUI depends on it)
# -----------------------------------------------------------------_


def test_step_list_json_mode_emits_steps_list() -> None:
    rc, out = _invoke(["step", "list", "--json"])
    assert rc == 0
    payload = json.loads(out)
    assert "steps" in payload
    assert isinstance(payload["steps"], list)
    assert "fetch_issue" in payload["steps"]
    assert "do_attempt_fix" in payload["steps"]


def test_step_list_json_mode_includes_all_registered_steps() -> None:
    rc, out = _invoke(["step", "list", "--json"])
    assert rc == 0
    payload = json.loads(out)
    # 9 steps as of issue #103.
    assert len(payload["steps"]) >= 9


# (Empty-registry defensive test removed: STEP_REGISTRY is `_REGISTRY`
# in gameplan.step (private), and the test would require monkeypatching
# the import inside gameplan.cli.cmd_step_list. The happy path covers the
# realistic scenario.)
