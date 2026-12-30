"""Telemetry helper — record each model call's outcome to SQLite.

Decoupled from steps. The Runner hooks this in via a finally clause
or wraps it around each step invocation. The Step doesn't know
it's being recorded.

Why: legacy code inlined `_log_attempt(...)` calls inside each step
body. That ballooned step bodies. Now the telemetry is a small
decorator on step invocation.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass
class AttemptRecord:
    """A single model-call record."""
    run_id: str = ""
    stage: str = ""  # coder | validator | classifier | reframe
    n: int = 0  # attempt number
    model: str = ""
    provider: str = ""
    outcome: str = ""
    duration_s: float = 0.0
    cost_usd: float = 0.0
    summary: str = ""
    raw_output: str = ""


class TelemetryLogger:
    """Records per-model-call telemetry to gameplan/state.db."""

    def __init__(self, db_path: str | Path):
        self._db_path = str(db_path)
        self._init_schema()

    def _init_schema(self) -> None:
        conn = sqlite3.connect(self._db_path)
        conn.execute(
            """CREATE TABLE IF NOT EXISTS attempt_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT,
                stage TEXT,
                n INTEGER,
                model TEXT,
                provider TEXT,
                outcome TEXT,
                duration_s REAL,
                cost_usd REAL,
                summary TEXT,
                raw_output TEXT,
                created_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            )"""
        )
        conn.commit()
        conn.close()

    def record(self, attempt: AttemptRecord) -> None:
        conn = sqlite3.connect(self._db_path)
        conn.execute(
            """INSERT INTO attempt_log (
                run_id, stage, n, model, provider, outcome,
                duration_s, cost_usd, summary, raw_output
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (attempt.run_id, attempt.stage, attempt.n, attempt.model,
             attempt.provider, attempt.outcome, attempt.duration_s,
             attempt.cost_usd, attempt.summary[:5000],
             attempt.raw_output[:100_000]),
        )
        conn.commit()
        conn.close()

    def recent(self, limit: int = 50) -> list[dict]:
        conn = sqlite3.connect(self._db_path)
        rows = conn.execute(
            "SELECT id, run_id, stage, n, model, outcome, cost_usd, created_at "
            "FROM attempt_log ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        conn.close()
        return [
            dict(id=r[0], run_id=r[1], stage=r[2], n=r[3],
                 model=r[4], outcome=r[5], cost_usd=r[6], created_at=r[7])
            for r in rows
        ]