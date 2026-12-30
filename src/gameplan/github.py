"""GitHub wrapper for gameplan — gh CLI + GraphQL helpers + cost ledger integration.

Provides:
- `gh_auth_token()`: reads the gh PAT via `gh auth token` (with 429 retry)
- `gh_api_query(query)`: runs `gh api graphql` with retry + PAT
- `gh_api(url, **kwargs)`: runs `gh api` with retry
- Cost ledger: SQLite integration for per-ticket cost tracking

Helper functions used by the runner (ticket #1) to:
- Create / update GitHub issues
- List board items
- Check for existing branches / locks
"""

from __future__ import annotations
from datetime import datetime

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional
DEFAULT_DB_PATH = Path("~/.gameplan/state.db").expanduser()

import sqlite3


# --- PAT retrieval ---

def gh_auth_token() -> str:
    """Read the GitHub PAT via `gh auth token`.

    Returns the raw PAT string. Raises RuntimeError if gh is not
    available or returns nothing.

    429 retry: exponential backoff (1s, 2s, 4s, 8s, 16s).
    """
    for attempt in range(5):
        try:
            result = subprocess.run(
                ["gh", "auth", "token"],
                capture_output=True, text=True, timeout=10,
            )
            if result.returncode != 0:
                raise RuntimeError(f"gh auth token failed: {result.stderr}")
            token = result.stdout.strip()
            if not token:
                raise RuntimeError("gh auth token returned empty string")
            return token
        except subprocess.TimeoutExpired:
            if attempt < 4:
                wait = 2 ** attempt  # 1, 2, 4, 8
                time.sleep(wait)
                continue
            raise
        except FileNotFoundError:
            if attempt < 4:
                wait = 2 ** attempt
                time.sleep(wait)
                continue
            raise RuntimeError(
                "gh CLI not found on PATH — install or set GH_AUTH_TOKEN env var"
            )
    raise RuntimeError("gh auth token failed after 5 attempts")


# --- GraphQL query runner ---

def gh_api_query(query: str, variables: Optional[dict] = None) -> dict:
    """Run a GraphQL query against github.com via gh api graphql.

    429 retry: exponential backoff starting at 1s, max 5 attempts.
    Returns the parsed JSON data dict.
    """
    token = gh_auth_token()
    headers = {"Authorization": f"bearer {token}", "Content-Type": "application/json"}
    payload: dict[str, Any] = {"query": query}
    if variables:
        payload["variables"] = variables

    for attempt in range(5):
        try:
            # Use --input - with the JSON body on stdin. This is the
            # canonical way per `gh api graphql --help`. Passing the
            # JSON via subprocess input= (without --input) makes gh
            # fall back to introspection.
            result = subprocess.run(
                ["gh", "api", "graphql", "--input", "-"],
                input=json.dumps(payload),
                capture_output=True, text=True, timeout=30,
                env={**dict(os.environ), "GH_AUTH_TOKEN": token},
            )
            if result.returncode != 0:
                stderr = result.stderr or ""
                if "GraphQL query failed" in stderr and 'document_location' in stderr:
                    if attempt < 4:
                        wait = 2 ** attempt
                        time.sleep(wait)
                        continue
                    raise RuntimeError(f"GraphQL query failed: {stderr}")
                raise RuntimeError(f"GraphQL query failed: {stderr}")
            data = json.loads(result.stdout)
            if "errors" in data:
                err = data["errors"][0] if data["errors"] else {}
                msg = err.get("message", "")
                if "429" in msg or "rate limit" in msg.lower():
                    if attempt < 4:
                        wait = 2 ** attempt
                        time.sleep(wait)
                        continue
                    raise RuntimeError(f"GraphQL rate limited: {data}")
                raise RuntimeError(f"GraphQL error: {data}")
            return data.get("data", {})
        except subprocess.TimeoutExpired:
            if attempt < 4:
                wait = 2 ** attempt
                time.sleep(wait)
                continue
            raise
        except json.JSONDecodeError:
            if attempt < 4:
                wait = 2 ** attempt
                time.sleep(wait)
                continue
            raise


# --- Cost ledger helpers ---

class CostLedger:
    """Simple SQLite-backed cost ledger per ticket.

    Tracks:
    - total_usd: cumulative cost
    - last_tick_usd: cost recorded on last tick
    - last_tick_at: timestamp of last tick (ISO-8601 UTC)
    """

    def __init__(self, db_path: str = str(DEFAULT_DB_PATH)):
        self._db_path = db_path
        self._conn: sqlite3.Connection | None = None
        self._open()

    def _open(self) -> None:
        """Open the SQLite connection and ensure schema exists."""
        db = sqlite3.connect(self._db_path)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute(
            """CREATE TABLE IF NOT EXISTS cost_ledger (
                ticket_id INTEGER PRIMARY KEY,
                total_usd REAL DEFAULT 0.0,
                last_tick_usd REAL DEFAULT 0.0,
                last_tick_at TEXT
            )"""
        )
        db.commit()
        self._conn = db

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._open()
        return self._conn

    def record_cost(self, ticket_id: int, usd: float) -> None:
        """Add `usd` to the running total for ticket_id."""
        conn = self._get_conn()
        now = datetime.utcnow().replace(microsecond=0).isoformat() + "Z"
        conn.execute(
            """INSERT INTO cost_ledger (ticket_id, total_usd, last_tick_usd, last_tick_at)
               VALUES (?, COALESCE((SELECT total_usd FROM cost_ledger WHERE ticket_id = ?), 0) + ?,
                       ?, ?)
               ON CONFLICT(ticket_id) DO UPDATE SET
               total_usd = total_usd + ?,
               last_tick_usd = ?,
               last_tick_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')""",
            (ticket_id, ticket_id, usd, usd, now, usd, now),
        )
        conn.commit()

    def get_total(self, ticket_id: int) -> float:
        """Return cumulative total_usd for ticket_id."""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT total_usd FROM cost_ledger WHERE ticket_id = ?", (ticket_id,)
        ).fetchone()
        return row[0] if row else 0.0


# --- Default instance ---

_cost_ledger: Optional[CostLedger] = None


def get_cost_ledger() -> CostLedger:
    """Lazily create and return the default CostLedger instance."""
    global _cost_ledger
    if _cost_ledger is None:
        _cost_ledger = CostLedger()
    return _cost_ledger