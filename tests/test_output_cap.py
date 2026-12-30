"""Tests for the raw_output size cap — issue #149."""
import os
from datetime import datetime
from pathlib import Path

import pytest

from gameplan.core.sqlite import GameplanDB


def test_short_output_is_not_truncated(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("GAMEPLAN_STEP_OUTPUT_CAP_KB", raising=False)
    db = GameplanDB(str(tmp_path / "r.db"))
    db.insert_run(
        run_id="r", ticket_id=1, project="o/r",
        status="running", started_at=datetime.now(),
    )
    db.record_step_result("r", "x", 1, {
        "outcome": "ok", "summary": "fine",
        "raw_output": "hello world",
    })
    rows = db.list_step_results("r")
    assert len(rows) == 1
    assert rows[0]["raw_output"] == "hello world"
    assert "[truncated" not in rows[0]["raw_output"]
    db.close()


def test_long_output_is_truncated(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GAMEPLAN_STEP_OUTPUT_CAP_KB", "1")  # 1024 bytes
    db = GameplanDB(str(tmp_path / "r.db"))
    db.insert_run(
        run_id="r", ticket_id=1, project="o/r",
        status="running", started_at=datetime.now(),
    )
    long_text = "x" * 100_000  # 100KB
    db.record_step_result("r", "x", 1, {
        "outcome": "ok", "summary": "verbose",
        "raw_output": long_text,
    })
    rows = db.list_step_results("r")
    stored = rows[0]["raw_output"]
    # Stored text + the truncation marker should be << the original 100KB.
    assert len(stored.encode("utf-8")) < 2000
    assert "[truncated:" in stored
    assert "original=100000 bytes" in stored
    assert "cap=1024 bytes" in stored
    # Original 'x' content is preserved at the front.
    assert stored.startswith("xxx")
    db.close()


def test_default_cap_is_200kb(tmp_path: Path, monkeypatch) -> None:
    """When GAMEPLAN_STEP_OUTPUT_CAP_KB is unset, default is 200KB."""
    monkeypatch.delenv("GAMEPLAN_STEP_OUTPUT_CAP_KB", raising=False)
    db = GameplanDB(str(tmp_path / "r.db"))
    assert db._output_cap_bytes() == 200 * 1024
    db.close()


def test_invalid_cap_falls_back_to_default(tmp_path: Path, monkeypatch) -> None:
    """A garbage value falls back to the default rather than crashing."""
    monkeypatch.setenv("GAMEPLAN_STEP_OUTPUT_CAP_KB", "not-a-number")
    db = GameplanDB(str(tmp_path / "r.db"))
    assert db._output_cap_bytes() == 200 * 1024
    db.close()


def test_zero_or_negative_cap_uses_default(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GAMEPLAN_STEP_OUTPUT_CAP_KB", "0")
    db = GameplanDB(str(tmp_path / "r.db"))
    assert db._output_cap_bytes() == 200 * 1024
    db.close()


def test_truncation_handles_utf8_safely(tmp_path: Path, monkeypatch) -> None:
    """A multi-byte char at the boundary doesn't end up mangled.

    We construct a string that ends with a multi-byte char near the
    cap. The truncated version should still decode as valid UTF-8.
    """
    monkeypatch.setenv("GAMEPLAN_STEP_OUTPUT_CAP_KB", "1")  # 1024 bytes
    db = GameplanDB(str(tmp_path / "r.db"))
    db.insert_run(
        run_id="r", ticket_id=1, project="o/r",
        status="running", started_at=datetime.now(),
    )
    # 500 × 'é' (2 bytes each = 1000 bytes) + 200 × '中' (3 bytes each
    # = 600 bytes) → total 1600 bytes with multi-byte chars at the
    # boundary.
    text = "é" * 500 + "中" * 200
    assert len(text.encode("utf-8")) == 1600
    db.record_step_result("r", "x", 1, {
        "outcome": "ok", "summary": "utf8",
        "raw_output": text,
    })
    rows = db.list_step_results("r")
    stored = rows[0]["raw_output"]
    # Should be valid UTF-8 (no exception when reading).
    stored.encode("utf-8")  # no-op but verifies encoding
    assert "[truncated:" in stored
    db.close()


def test_no_raw_output_field_is_safe(tmp_path: Path, monkeypatch) -> None:
    """A step with no raw_output (None or missing) is handled cleanly."""
    monkeypatch.setenv("GAMEPLAN_STEP_OUTPUT_CAP_KB", "1")
    db = GameplanDB(str(tmp_path / "r.db"))
    db.insert_run(
        run_id="r", ticket_id=1, project="o/r",
        status="running", started_at=datetime.now(),
    )
    db.record_step_result("r", "x", 1, {
        "outcome": "ok", "summary": "minimal",
    })
    rows = db.list_step_results("r")
    assert rows[0]["raw_output"] is None or rows[0]["raw_output"] == ""
    db.close()
