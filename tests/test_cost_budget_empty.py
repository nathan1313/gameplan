"""Tests for `gameplan cost --budget <run-id>` empty state — issue #134.

The prior shape printed a header line and no rows when the cost_ledger
had no entries for the run, which looked broken. Now we tell the operator
what to do next.
"""

import io
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

from gameplan.cli import main as cli_main
from gameplan.core.sqlite import GameplanDB


def _run(argv: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with redirect_stdout(buf):
        try:
            rc = cli_main(argv)
        except SystemExit as e:
            rc = e.code if isinstance(e.code, int) else 1
    return rc or 0, buf.getvalue()


def _make_db_with_run(tmp_path: Path, with_cost: bool) -> Path:
    """Init a GameplanDB at tmp_path/<db> with one run, optionally one cost row."""
    db_path = tmp_path / "state.db"
    db = GameplanDB(str(db_path))
    db.insert_run(
        run_id="test-run-001",
        ticket_id=1,
        project="example/project",
        status="completed",
        started_at=datetime(2026, 9, 21, tzinfo=timezone.utc),
    )
    if with_cost:
        db.record_cost(
            run_id="test-run-001",
            profile="example-coder",
            amount_usd=0.05,
        )
    db.close()
    return db_path


def test_cost_budget_empty_ledger(tmp_path: Path) -> None:
    """When cost_ledger has no rows for the run, print a clear empty-state."""
    db_path = _make_db_with_run(tmp_path, with_cost=False)
    rc, out = _run(["cost", "--budget", "test-run-001", "--db", str(db_path)])
    assert rc == 0
    assert "no spend recorded for this run yet" in out
    assert "as soon as the first step completes" in out
    assert "(no profile rows in cost_ledger for this run)" in out


def test_cost_budget_populated_ledger(tmp_path: Path) -> None:
    """When cost_ledger has rows, render the table normally (no empty-state)."""
    db_path = _make_db_with_run(tmp_path, with_cost=True)
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    (profiles_dir / "example-coder.yaml").write_text(
        "name: example-coder\n"
        "model:\n"
        "  provider: openrouter\n"
        "  id: deepseek/deepseek-v4-flash\n"
        "system_prompt: test\n"
        "prompt_template: test\n"
        "budget_usd: 0.50\n"
    )
    rc, out = _run([
        "cost", "--budget", "test-run-001",
        "--db", str(db_path),
        "--profiles-dir", str(profiles_dir),
    ])
    assert rc == 0
    assert "no spend recorded" not in out
    assert "example-coder" in out
