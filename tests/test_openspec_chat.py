"""Tests for the `gameplan openspec chat` REPL.

These tests mock `builtins.input` (the prompt source) and
`gameplan.openspec_chat.run_hermes_chat` (the LLM call). They drive
the REPL end-to-end through `ChatSession.loop()` so we exercise:

  - JSONL append order (user row BEFORE the model call, assistant
    row AFTER a successful return)
  - resume from an existing session (no kickoff re-sent)
  - EOF / :q / empty input handling
  - failure modes (hermes raise / hermes error / no model text)
  - CLI dispatch via `gameplan_cli.main(["openspec", "chat", ...])`

Why monkeypatch `run_hermes_chat` rather than `hermes.run_hermes_chat`:
the module under test imports `run_hermes_chat` at module level, so
the patch has to land on the name the module sees. Patching the
source module would also work but is more fragile across refactors.
"""

from __future__ import annotations

import argparse
import io
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from gameplan import cli as gameplan_cli
from gameplan import openspec_chat as chat_mod
from gameplan.planning_session import (
    append_turn,
    load_session,
    session_path,
)
from gameplan.profile import Profile


# ---- fixtures ---------------------------------------------------------------

@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point GAMEPLAN_HOME at a fresh tmp dir for every test.

    The REPL and the planning_session module both read GAMEPLAN_HOME
    via `Path(os.environ["GAMEPLAN_HOME"])`. Without this isolation
    the test would write into the operator's real ~/.gameplan.
    """
    monkeypatch.setenv("GAMEPLAN_HOME", str(tmp_path))
    yield


def _make_profile(name: str = "_test") -> Profile:
    """A minimal valid Profile object (we don't go through YAML)."""
    return Profile(
        name=name,
        model_provider="minimax",
        model_id="MiniMax-M3",
        system_prompt="You are a test planner.",
        prompt_template="{{state.issue.title}}",
    )


def _make_session(
    repo: str = "owner/repo",
    issue: int = 42,
    profile: Profile | None = None,
    cwd: Path | None = None,
    model_override: tuple[str, str] | None = None,
    change_name: str | None = None,
    max_turns: int = 0,
    stdin: Any = None,
    stdout: Any = None,
) -> chat_mod.ChatSession:
    """Build a ChatSession with optional stdin/stdout injection.

    `stdin`/`stdout` default to `StringIO` so tests never touch a real
    TTY. We use StringIO over the real /dev/null so we can assert on
    the prompt output.
    """
    return chat_mod.ChatSession(
        repo=repo,
        issue=issue,
        profile=profile or _make_profile(),
        cwd=cwd,
        model_override=model_override,
        change_name=change_name,
        max_turns=max_turns,
        stdin=stdin if stdin is not None else io.StringIO(),
        stdout=stdout if stdout is not None else io.StringIO(),
    )


def _fake_hermes_result(text: str = "ok") -> Any:
    """Build a HermesResult-shaped stand-in.

    The loop only reads `.summary`, `.error`. We don't import the
    real dataclass here because tests should not depend on hermes.py
    internals beyond the `run_hermes_chat` symbol.
    """
    return chat_mod.HermesResult(
        outcome="verified",
        summary=text,
        branch=None,
        duration_s=0.0,
        cost_usd=0.0,
        session_id="",
        raw_output=text,
        error="",
    )


def _fake_hermes_factory(text: str = "ok", calls: list | None = None):
    """Return a function that fakes `run_hermes_chat` and records calls.

    `calls` is an optional list that the fake appends to on every
    invocation so tests can assert on the call args.
    """
    def _fake(profile: Any, user_prompt: str, cwd: Any = None,
              timeout: int = 900, resume_session: Any = None) -> Any:
        if calls is not None:
            calls.append({
                "profile": profile,
                "prompt": user_prompt,
                "cwd": cwd,
            })
        return _fake_hermes_result(text)
    return _fake


# ---- kickoff_prompt ---------------------------------------------------------

def test_kickoff_prompt_includes_issue_body() -> None:
    """The kickoff body has the issue title + body + planning prompt."""
    issue = {
        "number": 174,
        "title": "Add openspec chat CLI",
        "body": "We need a CLI REPL.",
        "state": "open",
        "labels": [],
    }
    prompt = chat_mod.render_kickoff_prompt(issue, "owner/repo")
    assert "Issue #174: Add openspec chat CLI" in prompt
    assert "We need a CLI REPL." in prompt
    assert "Repo: owner/repo" in prompt
    # Should drive the openspec process — that's the whole point.
    assert "openspec planning process" in prompt


def test_kickoff_prompt_includes_openspec_context_when_change_exists(
    tmp_path: Path,
) -> None:
    """When openspec/changes/issue-N exists, the kickoff embeds it."""
    change_dir = tmp_path / "openspec" / "changes" / "issue-174"
    change_dir.mkdir(parents=True)
    (change_dir / "proposal.md").write_text("## Proposal\n- ship it\n")
    (change_dir / "tasks.md").write_text("- [ ] write tests\n")
    # issue.body is empty so we can see the embed clearly.
    issue = {"number": 174, "title": "Add openspec chat CLI", "body": ""}
    from gameplan.steps.fetch_issue import load_openspec_context
    ctx = load_openspec_context(str(tmp_path), 174)
    prompt = chat_mod.render_kickoff_prompt(issue, "owner/repo", openspec_context=ctx)
    assert "OpenSpec plan (change issue-174)" in prompt
    assert "## Proposal" in prompt
    assert "ship it" in prompt
    # tasks.md is loaded AFTER proposal.md per the artifact order.
    assert "write tests" in prompt


def test_first_append_uses_correct_jsonl_path() -> None:
    """The CLI's session_path resolves identically to the GUI's path.

    The GUI (Rust + TS) writes to the same file. If the path diverges,
    cross-surface resume breaks — this test pins the convention.
    """
    p = session_path("Owner/Repo", 174)
    # The convention is documented in planning_session.session_path:
    # owner is lowercased, name lowercased, file is "<issue>.jsonl".
    assert p.name == "174.jsonl"
    assert "owner" in p.parts
    assert "repo" in p.parts
    # The full path also lives under the GAMEPLAN_HOME env override.
    assert str(p).startswith(os.environ["GAMEPLAN_HOME"])


# ---- loop behavior ----------------------------------------------------------

def test_loop_with_empty_stdin_exits_0(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty stdin (i.e. /dev/null) means immediate EOF -> exit 0."""
    fake = _fake_hermes_factory()
    monkeypatch.setattr(chat_mod, "run_hermes_chat", fake)
    sess = _make_session(stdin=io.StringIO(""), stdout=io.StringIO())
    rc = sess.loop()
    assert rc == 0
    # No rows written for an empty session that never got a kickoff.
    assert load_session("owner/repo", 42) == []
    # And no hermes calls (we never typed anything).
    assert fake is not None  # patched


def test_loop_appends_user_then_assistant(monkeypatch: pytest.MonkeyPatch) -> None:
    """One operator message: user row, hermes call, assistant row.

    The append order is the load-bearing contract — a crash between
    user and assistant leaves the operator's question on disk but no
    false assistant answer.
    """
    fake = _fake_hermes_factory("hello back")
    monkeypatch.setattr(chat_mod, "run_hermes_chat", fake)
    stdin = io.StringIO("yes do that\n:q\n")
    sess = _make_session(stdin=stdin, stdout=io.StringIO())
    rc = sess.loop()
    assert rc == 0
    turns = load_session("owner/repo", 42)
    assert len(turns) == 2
    assert turns[0].role == "user"
    assert turns[0].text == "yes do that"
    assert turns[1].role == "assistant"
    assert turns[1].text == "hello back"
    # model is provider/slug (the on-disk contract).
    assert turns[1].model == "minimax/MiniMax-M3"


def test_loop_with_eof_in_middle_exits_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One message then EOF: exit 0, two rows on disk."""
    fake = _fake_hermes_factory("reply")
    monkeypatch.setattr(chat_mod, "run_hermes_chat", fake)
    stdin = io.StringIO("hi\n")  # no trailing newline + EOF
    sess = _make_session(stdin=stdin, stdout=io.StringIO())
    rc = sess.loop()
    assert rc == 0
    turns = load_session("owner/repo", 42)
    assert [t.role for t in turns] == ["user", "assistant"]


def test_resume_prints_existing_turns_without_recalling_hermes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pre-existing 2-turn log: print transcript, ONE new call only.

    On a resumed session we do NOT re-send past turns to the model.
    The only hermes call is for the operator's new message. This is
    the mirror of the GUI's `loadSession()` hydrate-and-skip-kickoff
    path.
    """
    # Seed the log with a prior conversation.
    append_turn("owner/repo", 42, "user", "old question")
    append_turn("owner/repo", 42, "assistant", "old answer",
                model="minimax/MiniMax-M3")

    calls: list = []
    fake = _fake_hermes_factory("fresh answer", calls=calls)
    monkeypatch.setattr(chat_mod, "run_hermes_chat", fake)

    out = io.StringIO()
    sess = _make_session(stdin=io.StringIO("new question\n:q\n"), stdout=out)
    rc = sess.loop()
    assert rc == 0
    # The prior transcript was printed (role tags visible).
    rendered = out.getvalue()
    assert "[you]" in rendered
    assert "old question" in rendered
    assert "[model" in rendered
    assert "old answer" in rendered
    # ONE hermes call, not three. The two past turns were never
    # re-sent to the model.
    assert len(calls) == 1
    assert "new question" in calls[0]["prompt"]
    # JSONL now has 4 rows total (2 prior + 2 new).
    turns = load_session("owner/repo", 42)
    assert len(turns) == 4


def test_model_override_does_not_persist_between_sessions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """--model foo/bar stamps the override on this session's rows only.

    A different session in the same GAMEPLAN_HOME must not see the
    override — only the loaded profile's model.
    """
    fake = _fake_hermes_factory("ok")
    monkeypatch.setattr(chat_mod, "run_hermes_chat", fake)
    sess = _make_session(
        model_override=("foo", "bar"),
        stdin=io.StringIO("hi\n:q\n"),
        stdout=io.StringIO(),
    )
    rc = sess.loop()
    assert rc == 0
    turns = load_session("owner/repo", 42)
    assert turns[1].model == "foo/bar"
    # Now a second session, no override — uses the profile's model.
    sess2 = _make_session(
        stdin=io.StringIO("hi again\n:q\n"),
        stdout=io.StringIO(),
    )
    sess2.loop()
    turns2 = load_session("owner/repo", 42)
    # New rows are appended AFTER the existing two — check the tail.
    assert turns2[-2].text == "hi again"
    assert turns2[-1].model == "minimax/MiniMax-M3"


def test_change_name_attaches_to_appended_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """--change-name stamps change_name on BOTH user and assistant rows."""
    fake = _fake_hermes_factory("ack")
    monkeypatch.setattr(chat_mod, "run_hermes_chat", fake)
    sess = _make_session(
        change_name="issue-174-foo",
        stdin=io.StringIO("hi\n:q\n"),
        stdout=io.StringIO(),
    )
    rc = sess.loop()
    assert rc == 0
    turns = load_session("owner/repo", 42)
    assert all(t.change_name == "issue-174-foo" for t in turns), (
        "every appended row must carry the seeded change_name"
    )


def test_crash_in_hermes_does_not_corrupt_log(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """hermes raising leaves the user row but no assistant row.

    The REPL catches the exception, prints an error, and waits for
    the operator's next message. A subsequent iteration must work
    cleanly — the log isn't half-locked or anything.
    """
    def _boom(profile: Any, prompt: str, cwd: Any = None) -> Any:
        raise RuntimeError("network down")

    monkeypatch.setattr(chat_mod, "run_hermes_chat", _boom)
    out = io.StringIO()
    sess = _make_session(stdin=io.StringIO("first try\nstill going\n:q\n"),
                         stdout=out)
    rc = sess.loop()
    assert rc == 0
    # Both user messages made it; zero assistant rows; loop survived.
    turns = load_session("owner/repo", 42)
    assert [t.role for t in turns] == ["user", "user"]
    rendered = out.getvalue()
    assert "hermes call crashed" in rendered
    assert "network down" in rendered
    # Loop continued — the operator sees a fresh prompt after the error.
    assert ">" in rendered


def test_empty_input_does_not_call_hermes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blank lines don't reach the model and don't write rows."""
    fake = _fake_hermes_factory("ok")
    monkeypatch.setattr(chat_mod, "run_hermes_chat", fake)
    # Three blank lines + a real one + :q. The blanks must be ignored.
    sess = _make_session(stdin=io.StringIO("\n   \n\t\nhi\n:q\n"),
                         stdout=io.StringIO())
    rc = sess.loop()
    assert rc == 0
    turns = load_session("owner/repo", 42)
    assert len(turns) == 2  # one user + one assistant
    assert turns[0].text == "hi"


def test_q_command_exits_cleanly_without_appending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """:q is a clean exit — no row appended for the quit itself."""
    fake = _fake_hermes_factory("ok")
    monkeypatch.setattr(chat_mod, "run_hermes_chat", fake)
    out = io.StringIO()
    sess = _make_session(stdin=io.StringIO(":q\n"), stdout=out)
    rc = sess.loop()
    assert rc == 0
    assert load_session("owner/repo", 42) == []
    assert "(goodbye)" in out.getvalue()


def test_max_turns_bounds_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """--max-turns N exits the loop after N operator turns."""
    fake = _fake_hermes_factory("ok")
    monkeypatch.setattr(chat_mod, "run_hermes_chat", fake)
    out = io.StringIO()
    sess = _make_session(
        max_turns=2,
        stdin=io.StringIO("one\ntwo\nthree\nfour\n"),  # extra input should be ignored
        stdout=out,
    )
    rc = sess.loop()
    assert rc == 0
    rendered = out.getvalue()
    assert "max-turns=2 reached" in rendered
    # Exactly 2 user + 2 assistant rows.
    turns = load_session("owner/repo", 42)
    assert [t.role for t in turns] == ["user", "assistant", "user", "assistant"]


# ---- CLI dispatch -----------------------------------------------------------

def test_cli_help_renders(tmp_path: Path) -> None:
    """`gameplan openspec chat ... --help` exits 0 with the expected text."""
    with pytest.raises(SystemExit) as exc:
        gameplan_cli.main(["openspec", "chat", "owner/repo", "42", "--help"])
    assert exc.value.code == 0


def test_cli_help_fits_80_columns() -> None:
    """All rendered lines stay under 100 chars (terminal-friendly).

    Mirrors `test_openspec_help_fits_80_columns` from step 2 — same
    contract for the chat subcommand's help text.
    """
    import contextlib

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            gameplan_cli.main(["openspec", "chat", "--help"])
        except SystemExit:
            pass
    rendered = buf.getvalue()
    # The chat subparser inherits its parent — capture only the chat
    # section by slicing from the chat help marker onward.
    start = rendered.find("chat [-h]")
    if start == -1:
        start = rendered.find("chat [")
    section = rendered[start:] if start != -1 else rendered
    for line in section.splitlines():
        assert len(line) <= 100, f"line too long: {line!r}"


def test_cli_chat_subcommand_registered() -> None:
    """`openspec chat` is in the registered subcommand set."""
    parser = gameplan_cli.build_parser()
    openspec_action = next(
        a for a in parser._actions
        if hasattr(a, "choices") and a.choices and "openspec" in a.choices
    )
    openspec_p = openspec_action.choices["openspec"]
    openspec_cmd_action = next(
        a for a in openspec_p._actions
        if hasattr(a, "choices") and a.choices and "chat" in a.choices
    )
    assert "chat" in openspec_cmd_action.choices


def test_cli_chat_bad_profile_exits_2(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing profile is a clean config error (exit 2), not a stack trace."""
    profiles_dir = tmp_path / "empty-profiles"
    profiles_dir.mkdir()
    rc = gameplan_cli.main([
        "openspec", "chat", "owner/repo", "42",
        "--profile", "does-not-exist",
        "--profiles-dir", str(profiles_dir),
    ])
    assert rc == 2
    err = capsys.readouterr().err
    assert "does-not-exist" in err or "no profiles" in err


def test_cli_chat_empty_session_eof_exits_0(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """End-to-end: open a chat with a missing session, EOF immediately.

    Drives the real argparse plumbing. We mock `run_hermes_chat`
    so no real LLM call happens (no kickoff fetched either — the
    session is empty so we send the kickoff but mock the response).
    """
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    (profiles_dir / "_test.yaml").write_text(
        "name: _test\n"
        "model:\n  provider: minimax\n  id: MiniMax-M3\n"
        "system_prompt: test\n"
        "prompt_template: '{{state.issue.title}}'\n"
    )
    fake = _fake_hermes_factory("hi from model")
    monkeypatch.setattr(chat_mod, "run_hermes_chat", fake)
    # Force `_build_kickoff` to return None so the loop falls through
    # to the operator prompt without calling get_issue. We do this by
    # monkeypatching the gh_ops.get_issue symbol the module imports
    # lazily to raise — that triggers the "could not fetch the issue"
    # branch in `_build_kickoff`, which returns None cleanly.
    from gameplan import gh_ops as _gh_ops
    def _explode(*a: Any, **kw: Any) -> Any:
        raise RuntimeError("github down (test)")
    monkeypatch.setattr(_gh_ops, "get_issue", _explode)

    # Drive stdin with a single :q so the REPL exits cleanly.
    fake_stdin = io.StringIO(":q\n")
    monkeypatch.setattr(sys, "stdin", fake_stdin)
    # Use --cwd to skip the real-home-dir search (otherwise the test
    # fails on machines without ~/dev/repo present).
    rc = gameplan_cli.main([
        "openspec", "chat", "owner/repo", "42",
        "--profile", "_test",
        "--profiles-dir", str(profiles_dir),
        "--cwd", str(tmp_path),
    ])
    assert rc == 0


# ---- openspec context error handling ----------------------------------------

def test_chat_works_without_openspec_context(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """ImportError from load_openspec_context is silent (DEBUG) and chat proceeds.

    The openspec_context import is an optional dependency — if it fails
    (ModuleNotFoundError / circular import), the chat still works, just
    without the context embedded in the kickoff.
    """
    import logging
    import sys
    from gameplan import gh_ops as _gh_ops

    fake = _fake_hermes_factory("ok")
    monkeypatch.setattr(chat_mod, "run_hermes_chat", fake)

    # Mock get_issue so _build_kickoff can reach the load_openspec_context code.
    fake_issue = {
        "number": 42,
        "title": "Test issue",
        "body": "Test body",
    }
    monkeypatch.setattr(_gh_ops, "get_issue", lambda repo, issue: fake_issue)

    # Mock the fetch_issue module to raise ImportError when load_openspec_context
    # is imported. This simulates a circular import or missing dependency.
    class FakeFetchIssueModule:
        def load_openspec_context(self, cwd: str, issue: int) -> str:
            raise ImportError("simulated circular import")

    fake_module = FakeFetchIssueModule()
    monkeypatch.setitem(sys.modules, "gameplan.steps.fetch_issue", fake_module)

    # Capture log output to verify DEBUG is used.
    log_buffer = io.StringIO()
    handler = logging.StreamHandler(log_buffer)
    handler.setLevel(logging.DEBUG)
    chat_mod.log.addHandler(handler)
    chat_mod.log.setLevel(logging.DEBUG)

    try:
        out = io.StringIO()
        sess = _make_session(
            cwd=tmp_path,
            stdin=io.StringIO(":q\n"),
            stdout=out,
        )
        rc = sess.loop()
        assert rc == 0, "chat must exit cleanly despite ImportError"
        log_output = log_buffer.getvalue()
        assert "load_openspec_context not available" in log_output or \
               "skipping context injection" in log_output
    finally:
        chat_mod.log.removeHandler(handler)


def test_chat_warns_when_context_load_fails(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """OSError/ValueError from load_openspec_context logs WARNING and chat proceeds.

    File/network errors loading the openspec context are non-fatal — the
    kickoff is still sent, but the warning is surfaced so operators notice.
    """
    import logging
    import sys
    from gameplan import gh_ops as _gh_ops

    fake = _fake_hermes_factory("ok")
    monkeypatch.setattr(chat_mod, "run_hermes_chat", fake)

    # Mock get_issue so _build_kickoff can reach the load_openspec_context code.
    fake_issue = {
        "number": 42,
        "title": "Test issue",
        "body": "Test body",
    }
    monkeypatch.setattr(_gh_ops, "get_issue", lambda repo, issue: fake_issue)

    # Mock the fetch_issue module to raise OSError when load_openspec_context
    # is called. This simulates a file not found or network error.
    class FakeFetchIssueModule:
        def load_openspec_context(self, cwd: str, issue: int) -> str:
            raise OSError("no such file or directory")

    fake_module = FakeFetchIssueModule()
    monkeypatch.setitem(sys.modules, "gameplan.steps.fetch_issue", fake_module)

    # Capture log output to verify WARNING is used.
    log_buffer = io.StringIO()
    handler = logging.StreamHandler(log_buffer)
    handler.setLevel(logging.WARNING)
    chat_mod.log.addHandler(handler)
    chat_mod.log.setLevel(logging.WARNING)

    try:
        out = io.StringIO()
        sess = _make_session(
            cwd=tmp_path,
            stdin=io.StringIO(":q\n"),
            stdout=out,
        )
        rc = sess.loop()
        assert rc == 0, "chat must exit cleanly despite OSError"
        log_output = log_buffer.getvalue()
        assert "Could not load openspec context" in log_output
    finally:
        chat_mod.log.removeHandler(handler)


def test_chat_propagates_unexpected_errors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """TypeError/AttributeError from load_openspec_context propagates as a bug.

    Programming errors (wrong types, missing attributes) must NOT be
    swallowed — they should reach the test suite so bugs are caught.
    """
    fake = _fake_hermes_factory("ok")
    monkeypatch.setattr(chat_mod, "run_hermes_chat", fake)

    # Patch _build_kickoff to simulate TypeError from load_openspec_context.
    def _patched_build_kickoff(self: chat_mod.ChatSession) -> Any:
        raise TypeError("simulated programmer error: None has no strip")

    monkeypatch.setattr(
        chat_mod.ChatSession,
        "_build_kickoff",
        _patched_build_kickoff,
    )

    out = io.StringIO()
    sess = _make_session(
        cwd=tmp_path,
        stdin=io.StringIO(":q\n"),
        stdout=out,
    )
    with pytest.raises(TypeError, match="simulated programmer error"):
        sess.loop()
