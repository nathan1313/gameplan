"""Tests for do_store_artifact + do_fetch_artifact steps.

Uses real SQLite (the operator's default DB path is monkeypatched
to a tmp file for isolation). Tests:

- store: small file goes to blob column, large to external disk
- store: artifact_id is stable across re-stores (upsert by run+path)
- store: missing source returns failure
- store: validation for path, source_path, metadata types
- fetch: returns bytes matching what was stored
- fetch: roundtrip small + large
- fetch: missing artifact returns failure
- fetch: missing external file on disk returns failure
- fetch: creates destination parent dirs
- sha256: stored + verified match
"""

from __future__ import annotations

from pathlib import Path

import pytest

import gameplan.steps.do_store_artifact as mod
from gameplan.steps.do_store_artifact import DoFetchArtifactStep, DoStoreArtifactStep


@pytest.fixture
def tmp_db(tmp_path: Path, monkeypatch):
    """Redirect the default DB path to a tmp file for the test."""
    db_path = str(tmp_path / "test.db")
    monkeypatch.setattr(mod, "DEFAULT_DB_PATH", db_path)
    # Also patch GameplanDB's DEFAULT_DB_PATH if it's referenced
    import gameplan.core.sqlite as sqlite_mod
    monkeypatch.setattr(sqlite_mod, "DEFAULT_DB_PATH", db_path)
    return db_path


@pytest.fixture
def tmp_artifacts(tmp_path: Path, monkeypatch):
    art_dir = tmp_path / "artifacts"
    monkeypatch.setattr(mod, "_ARTIFACT_DIR", art_dir)
    return art_dir


def test_store_small_file_goes_to_db(tmp_db, tmp_artifacts, tmp_path: Path):
    src = tmp_path / "src.txt"
    src.write_text("hello world")
    state = {
        "store_artifact_path": "test.txt",
        "store_artifact_source_path": str(src),
        "store_artifact_run_id": "run-1",
    }
    r = DoStoreArtifactStep().run(state, [])
    assert r.outcome == "success"
    assert r.data["location"] == "db"
    assert r.data["bytes_written"] == 11
    assert r.data["sha256"].startswith("b94")


def test_store_large_file_goes_to_disk(tmp_db, tmp_artifacts, tmp_path: Path):
    src = tmp_path / "big.bin"
    src.write_bytes(b"x" * 1_500_000)  # 1.5MB, over threshold
    state = {
        "store_artifact_path": "big.bin",
        "store_artifact_source_path": str(src),
        "store_artifact_run_id": "run-big",
    }
    r = DoStoreArtifactStep().run(state, [])
    assert r.outcome == "success"
    assert r.data["location"] == "disk"
    assert r.data["bytes_written"] == 1_500_000
    assert r.data["external_path"].endswith("big.bin")
    # File exists on disk
    assert Path(r.data["external_path"]).exists()


def test_store_missing_source_returns_failure(tmp_db, tmp_path: Path):
    state = {
        "store_artifact_path": "x",
        "store_artifact_source_path": str(tmp_path / "nope.txt"),
        "store_artifact_run_id": "r",
    }
    r = DoStoreArtifactStep().run(state, [])
    assert r.outcome == "failure"
    assert "not found" in r.data["error"]


def test_store_missing_path_returns_failure(tmp_db):
    r = DoStoreArtifactStep().run(
        {"store_artifact_source_path": "/tmp/x", "store_artifact_run_id": "r"}, []
    )
    assert r.outcome == "failure"
    assert "store_artifact_path" in r.data["error"]


def test_store_missing_source_path_returns_failure(tmp_db):
    r = DoStoreArtifactStep().run(
        {"store_artifact_path": "x", "store_artifact_run_id": "r"}, []
    )
    assert r.outcome == "failure"


def test_store_invalid_metadata_returns_failure(tmp_db, tmp_path: Path):
    src = tmp_path / "x.txt"
    src.write_text("hi")
    r = DoStoreArtifactStep().run(
        {
            "store_artifact_path": "x",
            "store_artifact_source_path": str(src),
            "store_artifact_run_id": "r",
            "store_artifact_metadata": "not-a-dict",
        }, []
    )
    assert r.outcome == "failure"
    assert "metadata" in r.data["error"]


def test_store_uses_state_run_id_when_no_explicit_id(tmp_db, tmp_path: Path):
    src = tmp_path / "x.txt"
    src.write_text("hi")
    state = {
        "store_artifact_path": "x",
        "store_artifact_source_path": str(src),
        "run_id": "default-run",
    }
    r = DoStoreArtifactStep().run(state, [])
    assert r.outcome == "success"
    assert r.data["run_id"] == "default-run"


def test_store_without_any_run_id_returns_failure(tmp_db, tmp_path: Path):
    src = tmp_path / "x.txt"
    src.write_text("hi")
    r = DoStoreArtifactStep().run(
        {"store_artifact_path": "x", "store_artifact_source_path": str(src)}, []
    )
    assert r.outcome == "failure"
    assert "run_id" in r.data["error"]


# ---------- fetch ----------


def test_fetch_small_roundtrip(tmp_db, tmp_artifacts, tmp_path: Path):
    src = tmp_path / "src.txt"
    src.write_text("hello world")
    DoStoreArtifactStep().run(
        {"store_artifact_path": "test.txt",
         "store_artifact_source_path": str(src),
         "store_artifact_run_id": "run-fetch"}, []
    )

    dest = tmp_path / "fetched.txt"
    r = DoFetchArtifactStep().run(
        {
            "fetch_artifact_run_id": "run-fetch",
            "fetch_artifact_path": "test.txt",
            "fetch_artifact_destination": str(dest),
        }, []
    )
    assert r.outcome == "success"
    assert dest.exists()
    assert dest.read_text() == "hello world"
    assert r.data["bytes_written"] == 11
    assert r.data["source"] == "db"


def test_fetch_large_roundtrip(tmp_db, tmp_artifacts, tmp_path: Path):
    big_data = b"y" * 1_500_000
    src = tmp_path / "big.bin"
    src.write_bytes(big_data)
    DoStoreArtifactStep().run(
        {"store_artifact_path": "big.bin",
         "store_artifact_source_path": str(src),
         "store_artifact_run_id": "run-big"}, []
    )

    dest = tmp_path / "fetched.bin"
    r = DoFetchArtifactStep().run(
        {
            "fetch_artifact_run_id": "run-big",
            "fetch_artifact_path": "big.bin",
            "fetch_artifact_destination": str(dest),
        }, []
    )
    assert r.outcome == "success"
    assert dest.read_bytes() == big_data
    assert r.data["source"] == "disk"


def test_fetch_missing_artifact_returns_failure(tmp_db, tmp_path: Path):
    r = DoFetchArtifactStep().run(
        {
            "fetch_artifact_run_id": "missing-run",
            "fetch_artifact_path": "missing.txt",
            "fetch_artifact_destination": str(tmp_path / "out.txt"),
        }, []
    )
    assert r.outcome == "failure"
    assert "not found" in r.data["error"]


def test_fetch_missing_external_file_returns_failure(tmp_db, tmp_artifacts, tmp_path: Path):
    """If the external artifact was deleted from disk but the DB row exists,
    fetch should fail with a clear error."""
    import sqlite3
    src = tmp_path / "big.bin"
    src.write_bytes(b"z" * 1_500_000)
    DoStoreArtifactStep().run(
        {"store_artifact_path": "big.bin",
         "store_artifact_source_path": str(src),
         "store_artifact_run_id": "run-missing"}, []
    )

    # Delete the external file
    import gameplan.steps.do_store_artifact as mod
    external = tmp_artifacts / "run-missing" / "big.bin"
    assert external.exists()
    external.unlink()

    r = DoFetchArtifactStep().run(
        {
            "fetch_artifact_run_id": "run-missing",
            "fetch_artifact_path": "big.bin",
            "fetch_artifact_destination": str(tmp_path / "out.bin"),
        }, []
    )
    assert r.outcome == "failure"
    assert "missing on disk" in r.data["error"]


def test_fetch_creates_parent_dirs(tmp_db, tmp_path: Path):
    src = tmp_path / "src.txt"
    src.write_text("nested")
    DoStoreArtifactStep().run(
        {"store_artifact_path": "x",
         "store_artifact_source_path": str(src),
         "store_artifact_run_id": "r"}, []
    )
    dest = tmp_path / "deep" / "nested" / "out.txt"
    r = DoFetchArtifactStep().run(
        {
            "fetch_artifact_run_id": "r",
            "fetch_artifact_path": "x",
            "fetch_artifact_destination": str(dest),
        }, []
    )
    assert r.outcome == "success"
    assert dest.exists()


def test_fetch_missing_destination_returns_failure(tmp_db):
    r = DoFetchArtifactStep().run(
        {"fetch_artifact_run_id": "r", "fetch_artifact_path": "x"}, []
    )
    assert r.outcome == "failure"


# ---------- stability ----------


def test_store_overwrites_same_path(tmp_db, tmp_path: Path):
    """Re-storing the same (run_id, path) replaces the row (upsert)."""
    src1 = tmp_path / "v1.txt"
    src1.write_text("v1")
    DoStoreArtifactStep().run(
        {"store_artifact_path": "f",
         "store_artifact_source_path": str(src1),
         "store_artifact_run_id": "r"}, []
    )

    src2 = tmp_path / "v2.txt"
    src2.write_text("v2")
    r2 = DoStoreArtifactStep().run(
        {"store_artifact_path": "f",
         "store_artifact_source_path": str(src2),
         "store_artifact_run_id": "r"}, []
    )
    assert r2.outcome == "success"

    # Fetch should get v2
    dest = tmp_path / "out.txt"
    r3 = DoFetchArtifactStep().run(
        {"fetch_artifact_run_id": "r", "fetch_artifact_path": "f",
         "fetch_artifact_destination": str(dest)}, []
    )
    assert r3.outcome == "success"
    assert dest.read_text() == "v2"


def test_sha256_verified_on_roundtrip(tmp_db, tmp_path: Path):
    src = tmp_path / "x.txt"
    src.write_text("checksum test")
    sr = DoStoreArtifactStep().run(
        {"store_artifact_path": "c",
         "store_artifact_source_path": str(src),
         "store_artifact_run_id": "r"}, []
    )
    assert sr.outcome == "success"
    expected_sha = sr.data["sha256"]

    dest = tmp_path / "out.txt"
    fr = DoFetchArtifactStep().run(
        {"fetch_artifact_run_id": "r", "fetch_artifact_path": "c",
         "fetch_artifact_destination": str(dest)}, []
    )
    assert fr.data["sha256"] == expected_sha
