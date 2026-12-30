"""DoStoreArtifactStep + DoFetchArtifactStep — versioned artifact cache.

Until now we have do_remember for notes and GameplanDB for
structured run data, but no place for binary artifacts:
test result XML/JSON files, screenshots, compiled binaries,
coverage reports, performance traces. Common pattern: run tests
locally → produce coverage report → next plan wants to compare
coverage against last week → no way to fetch last week's coverage
from a prior run.

Storage layout:
  ~/.gameplan/artifacts/<run_id>/<path>  (large files)
  GameplanDB.artifacts table             (small files < 1MB, blob)

do_store_artifact:
  Reads state.store_artifact_source_path (a file on disk)
  If size < 1MB, writes the blob to artifacts table
  Otherwise writes to ~/.gameplan/artifacts/<run_id>/<path> and
  stores external_path reference

do_fetch_artifact:
  Reads state.fetch_artifact_run_id (default current run_id)
  Reads state.fetch_artifact_path (logical key)
  Writes the artifact to state.fetch_artifact_destination
  Returns success with the bytes written + source location

State keys (do_store_artifact):
    state.store_artifact_path           str (logical key, e.g. "coverage.xml")
    state.store_artifact_source_path    str (absolute path to file on disk)
    state.store_artifact_content_type   str (optional)
    state.store_artifact_metadata       dict (optional)
    state.store_artifact_run_id         str (default current run_id)

State keys (do_fetch_artifact):
    state.fetch_artifact_run_id         str (default current run_id)
    state.fetch_artifact_path           str (required)
    state.fetch_artifact_destination    str (required, absolute path)

State keys written (via StepResult.data):
    store: artifact_id, bytes_written, location ('db'|'disk')
    fetch: bytes_written, source_path, sha256

Outcomes:
    success         artifact stored/fetched
    failure         missing file, missing state, IO error
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
from pathlib import Path
from typing import Optional

from gameplan.core.sqlite import DEFAULT_DB_PATH, GameplanDB
from gameplan.step import Step, StepResult, step


_ARTIFACT_DIR = Path(os.environ.get("GAMEPLAN_ARTIFACTS", str(Path.home() / ".gameplan" / "artifacts")))
_INLINE_BLOB_THRESHOLD = 1_000_000  # 1MB


def _ensure_artifacts_table(db_path: str) -> None:
    """Create the artifacts table if it doesn't exist."""
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS artifacts (
                artifact_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                path TEXT NOT NULL,
                content_type TEXT,
                size_bytes INTEGER NOT NULL,
                sha256 TEXT NOT NULL,
                blob BLOB,
                external_path TEXT,
                created_at TEXT NOT NULL,
                metadata TEXT
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_artifacts_run_path ON artifacts(run_id, path)"
        )
        conn.commit()


def _sha256_of_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def _store(
    run_id: str,
    path: str,
    source: Path,
    content_type: Optional[str],
    metadata: Optional[dict],
    db_path: str,
) -> StepResult:
    if not source.exists():
        return StepResult.failure(
            error=f"source file not found: {source}",
            source_path=str(source),
        )

    size = source.stat().st_size
    sha = _sha256_of_file(source)

    _ensure_artifacts_table(db_path)

    # Stable artifact_id = sha of (run_id, path) — re-store overwrites
    artifact_id = hashlib.sha256(f"{run_id}::{path}".encode()).hexdigest()[:16]

    location = "db"
    blob = None
    external_path = None

    if size < _INLINE_BLOB_THRESHOLD:
        blob = source.read_bytes()
    else:
        location = "disk"
        ext_path = _ARTIFACT_DIR / run_id / path
        ext_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, ext_path)
        external_path = str(ext_path)

    created_at = _now_iso()
    meta_json = _json_dumps(metadata) if metadata else None

    with sqlite3.connect(db_path) as conn:
        # Upsert: delete any existing row with this id, then insert
        conn.execute("DELETE FROM artifacts WHERE artifact_id = ?", (artifact_id,))
        conn.execute(
            """INSERT INTO artifacts (
                artifact_id, run_id, path, content_type, size_bytes,
                sha256, blob, external_path, created_at, metadata
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                artifact_id,
                run_id,
                path,
                content_type,
                size,
                sha,
                blob,
                external_path,
                created_at,
                meta_json,
            ),
        )
        conn.commit()

    return StepResult.success(
        artifact_id=artifact_id,
        bytes_written=size,
        location=location,
        sha256=sha,
        run_id=run_id,
        artifact_path=path,
        external_path=external_path,
    )


def _fetch(
    run_id: str,
    path: str,
    destination: Path,
    db_path: str,
) -> StepResult:
    _ensure_artifacts_table(db_path)

    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            """SELECT * FROM artifacts
               WHERE run_id = ? AND path = ?
               ORDER BY created_at DESC LIMIT 1""",
            (run_id, path),
        ).fetchone()

    if row is None:
        return StepResult.failure(
            error=f"artifact not found: run_id={run_id} path={path}",
            run_id=run_id,
            artifact_path=path,
        )

    # Decode to dict
    d = dict(row)
    if d.get("blob") is not None:
        bytes_data = d["blob"]
        source = "db"
        source_path = None
    elif d.get("external_path"):
        ext = Path(d["external_path"])
        if not ext.exists():
            return StepResult.failure(
                error=f"external artifact missing on disk: {ext}",
                run_id=run_id,
                artifact_path=path,
            )
        bytes_data = ext.read_bytes()
        source = "disk"
        source_path = str(ext)
    else:
        return StepResult.failure(
            error=f"artifact row has no blob and no external_path: {d.get('artifact_id')}",
            run_id=run_id,
            artifact_path=path,
        )

    # Write to destination
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(bytes_data)
    except OSError as e:
        return StepResult.failure(
            error=f"could not write destination: {e}",
            destination=str(destination),
        )

    return StepResult.success(
        bytes_written=len(bytes_data),
        source=source,
        source_path=source_path,
        destination=str(destination),
        sha256=d.get("sha256"),
        content_type=d.get("content_type"),
        run_id=run_id,
        artifact_path=path,
    )


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def _json_dumps(obj: dict) -> str:
    import json
    return json.dumps(obj)


def _validate_store_state(state: dict) -> StepResult | None:
    path = state.get("store_artifact_path")
    if not path or not isinstance(path, str):
        return StepResult.failure(
            error=f"store_artifact_path is required and must be str, got {path!r}"
        )
    src = state.get("store_artifact_source_path")
    if not src or not isinstance(src, str):
        return StepResult.failure(
            error=f"store_artifact_source_path is required and must be str, got {src!r}"
        )
    metadata = state.get("store_artifact_metadata")
    if metadata is not None and not isinstance(metadata, dict):
        return StepResult.failure(
            error=f"store_artifact_metadata must be dict, got {type(metadata).__name__}"
        )
    return None


def _validate_fetch_state(state: dict) -> StepResult | None:
    path = state.get("fetch_artifact_path")
    if not path or not isinstance(path, str):
        return StepResult.failure(
            error=f"fetch_artifact_path is required and must be str, got {path!r}"
        )
    dest = state.get("fetch_artifact_destination")
    if not dest or not isinstance(dest, str):
        return StepResult.failure(
            error=f"fetch_artifact_destination is required and must be str, got {dest!r}"
        )
    return None


@step
class DoStoreArtifactStep(Step):
    name = "do_store_artifact"

    def run(self, state: dict, profiles: list) -> StepResult:
        bad = _validate_store_state(state)
        if bad is not None:
            return bad

        run_id = state.get("store_artifact_run_id") or state.get("run_id")
        if not run_id:
            return StepResult.failure(
                error="store_artifact_run_id (or state.run_id) is required"
            )

        return _store(
            run_id=run_id,
            path=state["store_artifact_path"],
            source=Path(state["store_artifact_source_path"]),
            content_type=state.get("store_artifact_content_type"),
            metadata=state.get("store_artifact_metadata"),
            db_path=str(DEFAULT_DB_PATH),
        )


@step
class DoFetchArtifactStep(Step):
    name = "do_fetch_artifact"

    def run(self, state: dict, profiles: list) -> StepResult:
        bad = _validate_fetch_state(state)
        if bad is not None:
            return bad

        run_id = state.get("fetch_artifact_run_id") or state.get("run_id")
        if not run_id:
            return StepResult.failure(
                error="fetch_artifact_run_id (or state.run_id) is required"
            )

        return _fetch(
            run_id=run_id,
            path=state["fetch_artifact_path"],
            destination=Path(state["fetch_artifact_destination"]),
            db_path=str(DEFAULT_DB_PATH),
        )
