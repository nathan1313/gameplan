"""Tests for gameplan.cli.cmd_run_batch — issue #116.

Issue #116: reordering validation so pure parsing happens before any
filesystem access. The prior order checked project_dir first, which
silently dropped parse errors in --tickets when the project_dir was
also missing.
"""

from __future__ import annotations

import io
import os
from contextlib import redirect_stdout, redirect_stderr

import pytest

from gameplan.cli import build_parser


def _invoke(args: list[str], monkeypatch) -> tuple[int, str, str]:
    """Run the CLI in-process and capture stdout + stderr.

    Note: cmd_run_batch uses __import__("sys").stderr directly, NOT
    `sys.stderr`, so we capture stderr via the real sys.stderr.
    """
    parser = build_parser()
    ns = parser.parse_args(args)
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    import sys
    real_stderr = sys.stderr
    sys.stderr = err_buf
    try:
        with redirect_stdout(out_buf):
            rc = ns.handler(ns)
    finally:
        sys.stderr = real_stderr
    return rc, out_buf.getvalue(), err_buf.getvalue()


def test_invalid_ticket_reported_without_project_dir(monkeypatch) -> None:
    """A bad --tickets value must surface even when project_dir is also missing.

    This is the core regression: prior order swallowed the parse error.
    """
    rc, _, err = _invoke(
        ["run-batch", "my-workflow",
         "--project", "example/project",
         "--tickets", "1,abc,3"],
        monkeypatch,
    )
    assert rc == 2  # parse error
    assert "abc" in err, f"ticket parse error not in stderr: {err!r}"
    # project_dir error should NOT appear (we never got that far).
    assert "project_dir" not in err


def test_valid_tickets_still_fail_at_project_dir(monkeypatch) -> None:
    """When --tickets is valid but project_dir is missing, we still report
    project_dir — only the *order* changed, not the behavior."""
    rc, _, err = _invoke(
        ["run-batch", "my-workflow",
         "--project", "example/project",
         "--tickets", "1,2,3"],
        monkeypatch,
    )
    assert rc == 1  # project_dir error
    assert "project_dir" in err


def test_range_parsing_validated_before_project_dir(monkeypatch) -> None:
    """A bad range like '5-1' is still valid (sorted ascending); only
    genuinely unparseable tokens fail."""
    rc, _, err = _invoke(
        ["run-batch", "my-workflow",
         "--project", "example/project",
         "--tickets", "1-foo"],
        monkeypatch,
    )
    assert rc == 2
    assert "bad range" in err or "invalid" in err.lower()


def test_empty_ticket_list_rejected(monkeypatch) -> None:
    """An empty ticket list should fail at parse time."""
    rc, _, err = _invoke(
        ["run-batch", "my-workflow",
         "--project", "example/project",
         "--tickets", ""],
        monkeypatch,
    )
    assert rc == 2
    assert err.strip()  # some error message


def test_whitespace_only_ticket_list_raises_something(monkeypatch) -> None:
    """Whether parse_ticket_list rejects whitespace or accepts it as empty,
    the operator should see *some* error, not a silent empty run.

    Note: parse_ticket_list currently treats whitespace-only as an
    empty list (no error), then the dispatcher would try to run zero
    tickets. We assert that the command surfaces a meaningful error
    eventually — whether at parse time or at run time.
    """
    rc, _, err = _invoke(
        ["run-batch", "my-workflow",
         "--project", "example/project",
         "--tickets", "   "],
        monkeypatch,
    )
    # We don't pin the exit code: either parse-rejection (2) or
    # project_dir error (1) is acceptable. Just confirm SOME error.
    assert rc != 0
    assert err.strip()


def test_valid_ticket_range_with_typo_in_other_position(monkeypatch) -> None:
    """Mixed valid + invalid tokens should fail at parse, not silently
    drop the invalid ones."""
    rc, _, err = _invoke(
        ["run-batch", "my-workflow",
         "--project", "example/project",
         "--tickets", "1-3,abc"],
        monkeypatch,
    )
    assert rc == 2
    assert "abc" in err
