"""Tests for the planning session JSONL log.

Covers:
  - happy-path append + reload
  - concurrent appends (multiple threads writing in parallel)
  - truncation recovery (last line malformed is dropped on next read)
  - mid-file corruption (skipped, but later turns still load)
  - round-trip for the dataclass defaults (model/change_name)
  - iter_sessions across multiple repos/issues
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import sys
from pathlib import Path

import pytest

# point GAMEPLAN_HOME at a temp dir for the whole module
TMP_HOME = Path(os.environ.get("GAMEPLAN_HOME", str(Path.cwd() / ".gameplan-pytest-tmp")))


@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GAMEPLAN_HOME", str(tmp_path))
    yield


def test_append_then_load_roundtrip() -> None:
    from gameplan.planning_session import append_turn, load_session

    t = append_turn("owner/repo", 42, "user", "fix the thing")
    assert t.ts  # populated on append
    turns = load_session("owner/repo", 42)
    assert len(turns) == 1
    assert turns[0].role == "user"
    assert turns[0].text == "fix the thing"
    assert turns[0].ts == t.ts
    assert turns[0].model is None
    assert turns[0].change_name is None


def test_append_with_model_and_change_name() -> None:
    from gameplan.planning_session import append_turn, load_session

    append_turn("owner/repo", 42, "user", "fix")
    append_turn(
        "owner/repo", 42, "assistant",
        "I will rename the thing.",
        model="openai/gpt-4o-mini",
        change_name="issue-42-renaming",
    )
    turns = load_session("owner/repo", 42)
    assert len(turns) == 2
    assert turns[1].model == "openai/gpt-4o-mini"
    assert turns[1].change_name == "issue-42-renaming"


def test_session_path_owner_lowercased() -> None:
    from gameplan.planning_session import session_path

    # owner mixed-case goes to lowercase dirs (case-insensitive macOS,
    # case-sensitive Linux would otherwise double-write)
    p = session_path("Owner/Repo", 42)
    assert "owner" in p.parts
    assert "repo" in p.parts
    assert p.name == "42.jsonl"


def test_repo_must_have_slash() -> None:
    from gameplan.planning_session import session_path

    with pytest.raises(ValueError, match="owner/name"):
        session_path("just-a-name", 1)


def test_load_missing_session_returns_empty_list() -> None:
    from gameplan.planning_session import load_session

    assert load_session("owner/repo", 999) == []


def test_blank_lines_are_skipped() -> None:
    from gameplan.planning_session import append_turn, session_path, load_session

    append_turn("owner/repo", 42, "user", "hello")
    append_turn("owner/repo", 42, "assistant", "hi")
    # Insert a blank line into the log
    p = session_path("owner/repo", 42)
    with p.open("a") as f:
        f.write("\n\n\n")
    turns = load_session("owner/repo", 42)
    assert [t.text for t in turns] == ["hello", "hi"]


def test_last_line_truncated_dropped(tmp_path: Path, capsys) -> None:
    """Mid-write crash leaves an unparseable last line. On the next
    read, that line is dropped (not raised). A warning is printed to
    stderr so the operator notices."""
    from gameplan.planning_session import append_turn, session_path, load_session

    append_turn("owner/repo", 42, "user", "hello")
    p = session_path("owner/repo", 42)
    # Simulate a crash mid-write
    with p.open("a") as f:
        f.write('{"role": "assist')  # truncated JSON, no newline

    turns = load_session("owner/repo", 42)
    assert [t.text for t in turns] == ["hello"]
    err = capsys.readouterr().err
    assert "truncated" in err


def test_mid_file_corruption_keeps_going() -> None:
    """A corrupted line in the middle of the file is skipped, but
    later valid turns still load. We only drop the LAST line on
    crash-recovery semantics."""
    from gameplan.planning_session import append_turn, session_path, load_session

    append_turn("owner/repo", 42, "user", "hello")
    p = session_path("owner/repo", 42)
    with p.open("a") as f:
        f.write('{"role": "user", "text"\n')  # mid-file garbage
    append_turn("owner/repo", 42, "assistant", "hi")

    turns = load_session("owner/repo", 42)
    # Two valid turns + 1 skipped corrupted row
    assert [t.text for t in turns] == ["hello", "hi"]


def test_concurrent_appenders_dont_lose_lines() -> None:
    """Two threads appending in parallel both succeed; every line
    lands intact (no torn writes)."""
    from gameplan.planning_session import append_turn, load_session

    def writer(prefix: str, count: int) -> None:
        for i in range(count):
            append_turn("owner/repo", 42, "user", f"{prefix}-{i}")

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(writer, f"w{p}", 50) for p in range(4)]
        concurrent.futures.wait(futs)

    turns = load_session("owner/repo", 42)
    assert len(turns) == 200
    # Every line parses cleanly.
    texts = sorted(t.text for t in turns)
    assert texts == sorted(f"w{p}-{i}" for p in range(4) for i in range(50))


def test_iter_sessions_walks_all_repos(tmp_path: Path) -> None:
    from gameplan.planning_session import (
        append_turn, iter_sessions, sessions_root,
    )

    append_turn("alpha/repo-a", 1, "user", "hi")
    append_turn("alpha/repo-a", 2, "user", "hi")
    append_turn("beta/repo-b", 7, "user", "hi")

    found = sorted((o, r, i) for (o, r, i, _p) in iter_sessions())
    assert found == [
        ("alpha", "repo-a", 1),
        ("alpha", "repo-a", 2),
        ("beta", "repo-b", 7),
    ]


def test_iter_sessions_on_empty_root(tmp_path: Path, monkeypatch) -> None:
    """iter_sessions() when the root doesn't exist is a no-op."""
    monkeypatch.setenv("GAMEPLAN_HOME", str(tmp_path / "does-not-exist"))
    from gameplan.planning_session import iter_sessions
    assert list(iter_sessions()) == []


def test_session_exists() -> None:
    from gameplan.planning_session import (
        append_turn, session_exists,
    )

    assert session_exists("owner/repo", 42) is False
    append_turn("owner/repo", 42, "user", "hi")
    assert session_exists("owner/repo", 42) is True


def test_invalid_role_raises() -> None:
    from gameplan.planning_session import Turn

    with pytest.raises(ValueError, match="role"):
        Turn(role="not-user", text="x")


# ----------------------------------------------------------------------
# Path-traversal / injection rejection tests
# ----------------------------------------------------------------------

def test_session_path_rejects_path_traversal() -> None:
    """All 6 invalid cases from the security audit must raise ValueError."""
    from gameplan.planning_session import session_path

    # Case 1: "o/../../tmp/escaped" — classic escape out of sessions root
    with pytest.raises(ValueError, match="invalid chars"):
        session_path("o/../../tmp/escaped", 1)

    # Case 2: "owner/../etc" — parent-directory traversal
    with pytest.raises(ValueError, match="invalid chars"):
        session_path("owner/../etc", 1)

    # Case 3: "owner\\name" — Windows path separator
    with pytest.raises(ValueError, match="owner/name"):
        session_path("owner\\name", 1)

    # Case 4: "" (empty string)
    with pytest.raises(ValueError, match="owner/name"):
        session_path("", 1)

    # Case 5: "owner" (no slash)
    with pytest.raises(ValueError, match="owner/name"):
        session_path("owner", 1)

    # Case 6: issue=0 is not valid
    with pytest.raises(ValueError, match="non-zero"):
        session_path("owner/name", 0)

    # Sanity: valid calls still work
    p = session_path("nathan1313/gameplan", 42)
    assert p.name == "42.jsonl"
    assert "nathan1313" in p.parts
    assert "gameplan" in p.parts


def test_append_turn_rejects_traversal() -> None:
    """append_turn must raise before any file write when repo is invalid.

    All 6 audit cases must be rejected — same set as
    test_session_path_rejects_path_traversal.
    """
    from gameplan.planning_session import append_turn

    # Case 1: "o/../../tmp/escaped"
    with pytest.raises(ValueError):
        append_turn("o/../../tmp/escaped", 1, "user", "boom")

    # Case 2: "owner/../etc"
    with pytest.raises(ValueError):
        append_turn("owner/../etc", 1, "user", "boom")

    # Case 3: "owner\\name" — Windows backslash separator
    with pytest.raises(ValueError):
        append_turn("owner\\name", 1, "user", "boom")

    # Case 4: "" (empty string)
    with pytest.raises(ValueError):
        append_turn("", 1, "user", "boom")

    # Case 5: "owner" — no slash
    with pytest.raises(ValueError):
        append_turn("owner", 1, "user", "boom")

    # Case 6: issue=0
    with pytest.raises(ValueError):
        append_turn("owner/name", 0, "user", "boom")
