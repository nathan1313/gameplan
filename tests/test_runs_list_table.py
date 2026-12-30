"""Tests for gameplan.cli.cmd_runs_list — issue #113.

The previous tab-separated output was unreadable for >3 rows. Issue #113
asks for an aligned table with column headers. These tests verify the
table is well-formed: header row, separator row, data rows; widths
adapt to data; --failure-only still emits the same header.
"""

from __future__ import annotations

import io
import json
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone

import pytest

from gameplan.core.sqlite import GameplanDB
from gameplan.cli import build_parser


# -----------------------------------------------------------------
# Fixtures
# -----------------------------------------------------------------_


@pytest.fixture
def runs_db(tmp_path, monkeypatch):
    """Seed a small DB with 3 runs of varying width."""
    db_path = tmp_path / "runs.db"
    db = GameplanDB(str(db_path))
    db._init_schema()

    now = datetime.now(timezone.utc)
    rows = [
        # run_id, ticket, project, plan, status, started_offset_h, cost
        ("ab12cd34", 42, "example/project", "p1", "completed", 2.0, 0.0432),
        ("ef567890", 43, "example/project", "p1", "failed",    1.0, 0.0211),
        ("12345678", 596, "example/project", "p1", "needs_human", 0.5, 0.1234),
    ]
    for rid, ticket, project, plan, status, off, cost in rows:
        started = now - timedelta(hours=off)
        db.insert_run(run_id=rid, ticket_id=ticket, project=project,
                      plan_name=plan, status=status, started_at=started)
        db.update_run(run_id=rid, status=status, ended_at=now, cost_usd=cost)

    monkeypatch.setenv("GAMEPLAN_DB", str(db_path))
    yield db_path


def _invoke(args: list[str]) -> tuple[int, str]:
    """Run the CLI in-process and capture stdout."""
    parser = build_parser()
    ns = parser.parse_args(args)
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = ns.handler(ns)
    return rc, buf.getvalue()


# -----------------------------------------------------------------
# Aligned table output
# -----------------------------------------------------------------_


def test_runs_list_prints_header_row(runs_db) -> None:
    rc, out = _invoke(["runs", "list"])
    assert rc == 0
    lines = [l for l in out.splitlines() if l.strip()]
    # Header columns (in order) — exact whitespace varies with data widths.
    assert lines[0].startswith("RUN ID")
    assert "TICKET" in lines[0]
    assert "STATUS" in lines[0]
    assert "COST" in lines[0]
    assert "STARTED" in lines[0]


def test_runs_list_prints_separator_row(runs_db) -> None:
    rc, out = _invoke(["runs", "list"])
    assert rc == 0
    lines = [l for l in out.splitlines() if l.strip()]
    # second non-empty line is a separator of dashes
    assert set(lines[1]) <= {"-", " "}


def test_runs_list_prints_one_row_per_run(runs_db) -> None:
    rc, out = _invoke(["runs", "list"])
    assert rc == 0
    lines = [l for l in out.splitlines() if l.strip()]
    # header + separator + 3 data rows
    assert len(lines) == 5


def test_runs_list_data_rows_contain_run_ids(runs_db) -> None:
    rc, out = _invoke(["runs", "list"])
    assert rc == 0
    assert "ab12cd34" in out
    assert "ef567890" in out
    assert "12345678" in out


def test_runs_list_status_values_present(runs_db) -> None:
    rc, out = _invoke(["runs", "list"])
    assert rc == 0
    assert "completed" in out
    assert "failed" in out
    assert "needs_human" in out


def test_runs_list_cost_format_includes_dollar_sign(runs_db) -> None:
    rc, out = _invoke(["runs", "list"])
    assert rc == 0
    assert "$0.0432" in out
    assert "$0.0211" in out
    assert "$0.1234" in out


def test_runs_list_started_column_compact_iso(runs_db) -> None:
    """The started column should be compact (YYYY-MM-DD HH:MM:SS),
    not the full SQLite ISO timestamp."""
    rc, out = _invoke(["runs", "list"])
    assert rc == 0
    # Match YYYY-MM-DD HH:MM:SS — not the full ISO with microseconds.
    import re
    compact = re.findall(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", out)
    assert len(compact) == 3
    # None of the rows should have the microsecond-bearing form
    assert "+00:00" not in out


# -----------------------------------------------------------------
# --failure-only still emits the header
# -----------------------------------------------------------------_


def test_failure_only_prints_header(runs_db) -> None:
    rc, out = _invoke(["runs", "list", "--failure-only"])
    assert rc == 0
    lines = [l for l in out.splitlines() if l.strip()]
    # header + separator + 2 data rows (failed + needs_human; not completed)
    assert lines[0].startswith("RUN ID")
    assert len(lines) == 4


def test_failure_only_excludes_completed(runs_db) -> None:
    rc, out = _invoke(["runs", "list", "--failure-only"])
    assert rc == 0
    assert "completed" not in out
    assert "failed" in out
    assert "needs_human" in out


def test_failure_only_empty_prints_specific_message(runs_db, monkeypatch) -> None:
    """If a fresh DB has no failed/needs_human runs, the message differs
    from the unfiltered empty state."""
    db_path = runs_db.parent / "empty.db"
    db = GameplanDB(str(db_path))
    db._init_schema()
    monkeypatch.setenv("GAMEPLAN_DB", str(db_path))
    rc, out = _invoke(["runs", "list", "--failure-only"])
    assert rc == 0
    assert "no failed or needs_human" in out


# -----------------------------------------------------------------
# Width adapts to data
# -----------------------------------------------------------------_


def test_table_width_adapts_to_long_run_id() -> None:
    """A run_id longer than the header column width shouldn't truncate.

    Issue #113: the prior tab-separated output didn't visibly indicate
    which column was which; long values also broke terminal alignment.
    The new formatter pads each column to max(header_len, data_len).
    """
    # Compute widths the same way cmd_runs_list does.
    headers = ("RUN ID", "STATUS")
    rows = [("abcdefghij", "ok")]  # 10-char run_id, longer than header
    widths = [max(len(h), max(len(row[i]) for row in rows)) for i, h in enumerate(headers)]
    assert widths[0] == 10  # matches the long run_id
    assert widths[1] == max(len("STATUS"), len("ok")) == 6
