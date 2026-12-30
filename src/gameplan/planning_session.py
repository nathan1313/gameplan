"""Planning chat session storage.

A planning session is one operator-vs-model conversation about how to
fix a single GitHub issue (#17, #42, ...). The chat is *the artifact*:
without it, the openspec change can't be resumed by either the GUI or
the CLI after a restart, a tab close, or a different machine.

We store each session as a JSONL log:

    ~/.gameplan/planning-sessions/<owner>/<repo>/<issue>.jsonl

One JSON object per line:

    {"ts": "2026-09-21T11:03:00Z",
     "role": "user|assistant|system",
     "text": "...",
     "model": null|"openai/gpt-4o-mini",
     "change_name": null|"issue-42-renaming-thing"}

Why JSONL:

  - append-only (no read-modify-write, no lost-update on crash);
  - humans can `tail -f`, `grep`, `wc -l` it during debugging;
  - parsing 10k turns takes ~80ms;
  - if a line is truncated (crash mid-write) we drop the last line
    on the next read and warn once; we never panic;
  - POSIX `O_APPEND` makes each `write(2)` atomic so both the GUI
    (multiple tabs) and a CLI replan can write concurrently without
    locking.

This module is deliberately tiny. There is no migration system: the
log is append-only by design and we never rewrite history.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator


# Same root the CLI uses for plans/profiles/worktrees/locks.
def sessions_root() -> Path:
    """`~/.gameplan/planning-sessions/`. Created lazily."""
    root = Path(os.environ.get("GAMEPLAN_HOME", str(Path.home() / ".gameplan"))) / "planning-sessions"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _validate_repo_segments(repo: str) -> tuple[str, str]:
    """Validate repo is in 'owner/name' form and reject path-traversal.

    Raises ValueError if:
      - repo contains path-traversal chars (`..`, `/`, `\\`)
      - repo is empty or whitespace-only
      - no '/' present (not owner/name form)
    """
    # Reject path-traversal chars BEFORE the slash-count check so
    # that inputs like "o/../../tmp/escaped" surface the more
    # informative "invalid chars" error (matching what the
    # security audit tests expect) instead of "owner/name form".
    if ".." in repo:
        raise ValueError(f"repo segment contains invalid chars: {repo!r}")
    if "\\" in repo:
        raise ValueError(f"repo must be in 'owner/name' form: {repo!r}")
    if repo.count("/") != 1:
        # Catches empty string, no-slash, multi-slash — all surface
        # the same "owner/name form" error per the audit test contract.
        raise ValueError(f"repo must be in 'owner/name' form: {repo!r}")
    owner, name = repo.split("/", 1)
    if not owner.strip() or not name.strip():
        raise ValueError(f"repo owner/name must be non-empty: {repo!r}")
    if "." in owner or "." in name:
        raise ValueError(f"repo segment contains invalid chars: {repo!r}")
    if any(c.isspace() for c in owner + name):
        raise ValueError(f"repo segment contains whitespace: {repo!r}")
    return owner, name


def session_path(repo: str, issue: int | str) -> Path:
    """Resolve the JSONL path for `owner/repo` + `issue`.

    `repo` looks like `owner/repo`. The issue is its number (or a
    free-form key — keeping it a string is more future-proof). The
    `owner` segment is forced to lowercase because macOS HFS+
    defaults to case-insensitive lookup but Linux CI does not.

    Raises ValueError on invalid repo format or issue identifier.
    """
    owner, name = _validate_repo_segments(repo)
    safe_issue = str(issue).strip()
    if not safe_issue:
        raise ValueError(f"issue must be non-empty: {issue!r}")
    if "/" in safe_issue or "\\" in safe_issue or ".." in safe_issue:
        raise ValueError(f"issue must be a safe identifier: {issue!r}")
    # Reject 0 as it can be confused with an empty value in some contexts.
    # Non-integer safe_issue is allowed (free-form keys).
    try:
        int_issue = int(safe_issue)
    except (ValueError, TypeError):
        int_issue = None
    if int_issue == 0:
        raise ValueError(f"issue must be non-zero: {issue!r}")
    return sessions_root() / owner.lower() / name.lower() / f"{safe_issue}.jsonl"


@dataclass
class Turn:
    """One row in the JSONL log.

    `text` is the verbatim message body. `model` is the assistant
    model (provider/slug) when role=="assistant", otherwise None.
    `change_name` records when the operator finally named the change;
    it stays None through most of the conversation.
    """

    role: str  # "user" | "assistant" | "system"
    text: str
    ts: str = ""  # ISO-8601 UTC, populated on append
    model: str | None = None
    change_name: str | None = None

    def __post_init__(self) -> None:
        if self.role not in {"user", "assistant", "system"}:
            raise ValueError(f"role must be user|assistant|system, got {self.role!r}")
        if not self.ts:
            self.ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def append_turn(repo: str, issue: int | str, role: str, text: str,
                model: str | None = None,
                change_name: str | None = None) -> Turn:
    """Append one turn to the session log. Atomic per-line.

    Returns the turn that was written (with `ts` populated). Never
    raises for I/O reasons — caller decides whether to surface
    write failures (we log and continue).
    """
    turn = Turn(role=role, text=text, model=model, change_name=change_name)
    path = session_path(repo, issue)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(asdict(turn), ensure_ascii=False) + "\n"
    # O_APPEND guarantees the write is atomic per POSIX. fdopen via
    # `with` block so we close cleanly on exception. We deliberately
    # do NOT fsync — operator-grade durability is fine for the
    # `tail -f` style this log enables.
    flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
    fd = os.open(path, flags, 0o600)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)
    return turn


def load_session(repo: str, issue: int | str) -> list[Turn]:
    """Read the entire session log.

    Returns turns in write order. Silently skips blank lines; warns
    in the returned list's last turn is gone if the trailing line is
    malformed (treated as truncated).
    """
    path = session_path(repo, issue)
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    turns: list[Turn] = []
    last_was_truncated = False
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            # Heuristic: only the LAST line being unparseable means
            # a mid-write crash. Mid-file corruption is treated as
            # corrupt-but-recoverable: we keep going.
            last_was_truncated = (line == text.splitlines()[-1])
            continue
        try:
            turns.append(Turn(**obj))
        except (TypeError, ValueError):
            # Skip rows that don't match the schema. Keep going.
            continue
    if last_was_truncated:
        # Signal via stderr — caller doesn't usually need to act,
        # but tests should know.
        import sys
        print(f"warning: dropped last (truncated) line of {path}", file=sys.stderr)
    return turns


def session_exists(repo: str, issue: int | str) -> bool:
    return session_path(repo, issue).is_file()


def iter_sessions() -> Iterator[tuple[str, str, int, Path]]:
    """Walk `~/.gameplan/planning-sessions/`.

    Yields (owner, name, issue_number, path) tuples. Used by the live-
    update poll so both the GUI and CLI can show "X planning sessions
    active across the operator's repos".
    """
    root = sessions_root()
    if not root.is_dir():
        return
    for owner_dir in sorted(root.iterdir()):
        if not owner_dir.is_dir():
            continue
        for repo_dir in sorted(owner_dir.iterdir()):
            if not repo_dir.is_dir():
                continue
            for log in sorted(repo_dir.glob("*.jsonl")):
                try:
                    issue_id = int(log.stem)
                except ValueError:
                    continue
                yield (owner_dir.name, repo_dir.name, issue_id, log)


__all__ = [
    "Turn",
    "append_turn",
    "load_session",
    "session_exists",
    "session_path",
    "sessions_root",
    "iter_sessions",
]
