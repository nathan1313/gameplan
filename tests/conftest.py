"""Shared test fixtures for gameplan tests."""
from __future__ import annotations

import pytest
from pathlib import Path


@pytest.fixture
def tmp_locks_dir(tmp_path: Path) -> Path:
    """tmp_path-based locks directory."""
    locks = tmp_path / "locks"
    locks.mkdir()
    return locks


@pytest.fixture
def tmp_db_path(tmp_path: Path) -> Path:
    """tmp_path-based SQLite path."""
    return tmp_path / "state.db"


@pytest.fixture
def tmp_profiles_dir(tmp_path: Path) -> Path:
    """tmp_path-based profiles directory."""
    p = tmp_path / "profiles"
    p.mkdir()
    return p


@pytest.fixture
def tmp_plans_dir(tmp_path: Path) -> Path:
    """tmp_path-based plans directory."""
    p = tmp_path / "plans"
    p.mkdir()
    return p
