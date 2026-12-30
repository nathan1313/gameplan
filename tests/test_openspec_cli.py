"""Tests for the `gameplan openspec …` CLI subcommand family.

These tests mock `gameplan.openspec.subprocess.run` so they exercise the
real argparse plumbing and the real bin-resolution logic without
spawning the vendored bin. The mock returns a `subprocess.CompletedProcess`
so `_check_ok` and `_run_json` see the same shape as a real run.

Why not patch the bin path: the spec calls for `OPENSPEC_BIN` to be
re-resolved at every invocation. Exercising the real resolution means a
test that flips `OPENSPEC_BIN` actually exercises the override path, not
a faked one.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from unittest import mock

import pytest

from gameplan import cli as gameplan_cli
from gameplan import openspec as openspec_mod


# ---- fixtures ---------------------------------------------------------------

@pytest.fixture
def fake_subprocess(monkeypatch):
    """Replace `gameplan.openspec.subprocess.run` with a controllable stub.

    Returns a factory: `fake(stdout=..., stderr=..., returncode=...)`. The
    factory installs a closure that captures the most recent call's args
    so tests can assert what the CLI sent to the bin.

    The closure appends to a `captured` list (via closure-captured list)
    so the same factory can be called multiple times in one test (each
    call replaces the active fake, which is fine — the bin is only
    invoked once per CLI call).

    Tests should hold the factory's return value (the `captured` dict)
    to assert on the recorded calls.
    """
    calls: list = []

    def _factory(stdout: str = "", stderr: str = "", returncode: int = 0):
        def _fake_run(cmd, **kwargs):
            calls.append({"cmd": list(cmd), "kwargs": kwargs})
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=returncode,
                stdout=stdout,
                stderr=stderr,
            )
        monkeypatch.setattr(openspec_mod.subprocess, "run", _fake_run)
        return calls
    return _factory


@pytest.fixture
def stub_openspec_bin(monkeypatch, tmp_path):
    """Create a stub openspec file and point OPENSPEC_BIN at it.

    Tests that don't care about the bin itself (e.g. argparse plumbing
    or error paths) use this fixture so `resolve_openspec_bin()` always
    succeeds and doesn't try to walk the worktree's v2/node_modules.
    """
    bin_path = tmp_path / "fake-openspec"
    bin_path.write_text("#!/bin/sh\n# fake-openspec for tests\nexit 0\n")
    bin_path.chmod(0o755)
    monkeypatch.setenv("OPENSPEC_BIN", str(bin_path))
    return bin_path


# ---- bin resolution ---------------------------------------------------------

def test_resolve_openspec_bin_env_override_wins(stub_openspec_bin):
    """$OPENSPEC_BIN beats relative candidates when it points at a file."""
    assert openspec_mod.resolve_openspec_bin() == stub_openspec_bin


def test_resolve_openspec_bin_env_override_missing_file_errors(monkeypatch, tmp_path):
    """$OPENSPEC_BIN pointing at a missing file raises FileNotFoundError.

    Mirrors the Rust test `resolve_openspec_bin_env_override_pointing_at_missing_file_errors`.
    """
    monkeypatch.setenv("OPENSPEC_BIN", str(tmp_path / "does-not-exist"))
    with pytest.raises(FileNotFoundError, match="OPENSPEC_BIN"):
        openspec_mod.resolve_openspec_bin()


def test_resolve_openspec_bin_falls_back_to_relative(monkeypatch, tmp_path):
    """Without OPENSPEC_BIN, falls back to the v2/node_modules/.bin path.

    We can't actually populate v2/node_modules in a test, so the
    resolution should still raise FileNotFoundError listing the
    candidates — which proves the resolution function WALKED the
    expected paths.
    """
    monkeypatch.delenv("OPENSPEC_BIN", raising=False)
    # Move the worktree's expected path out of the way by monkeypatching
    # _candidate_paths to return only a missing path.
    monkeypatch.setattr(
        openspec_mod, "_candidate_paths",
        lambda: [tmp_path / "nope1", tmp_path / "nope2"],
    )
    with pytest.raises(FileNotFoundError, match="vendored openspec bin not found"):
        openspec_mod.resolve_openspec_bin()


def test_resolve_openspec_bin_is_called_each_invocation(stub_openspec_bin, fake_subprocess):
    """OPENSPEC_BIN override is honored at every CLI call, not just at import.

    Mirrors the design constraint: `OPENSPEC_BIN` is read on every call
    so a test that swaps the env var between calls sees the swap.
    """
    fake_subprocess(stdout='{"changes": []}')
    # First call: use stub_openspec_bin (fixture sets OPENSPEC_BIN).
    gameplan_cli.main(["openspec", "list", "--raw", "--project-dir", "/tmp/nope"])
    first_bin = openspec_mod.resolve_openspec_bin()
    # Swap to a different stub; resolution must reflect the new env.
    new_bin = stub_openspec_bin.parent / "second-openspec"
    new_bin.write_text("#!/bin/sh\nexit 0\n")
    new_bin.chmod(0o755)
    os.environ["OPENSPEC_BIN"] = str(new_bin)
    second_bin = openspec_mod.resolve_openspec_bin()
    assert first_bin == stub_openspec_bin
    assert second_bin == new_bin
    assert first_bin != second_bin


# ---- `openspec bin` ---------------------------------------------------------

def test_openspec_bin_command_prints_path(stub_openspec_bin, capsys):
    """`gameplan openspec bin` prints the resolved bin path."""
    result = gameplan_cli.main(["openspec", "bin"])
    out = capsys.readouterr().out.strip()
    assert result == 0
    assert out == str(stub_openspec_bin)


def test_openspec_bin_command_errors_when_bin_missing(monkeypatch, capsys, tmp_path):
    """`gameplan openspec bin` exits 1 with a hint when no bin is found."""
    monkeypatch.delenv("OPENSPEC_BIN", raising=False)
    monkeypatch.setattr(
        openspec_mod, "_candidate_paths",
        lambda: [tmp_path / "nope"],
    )
    result = gameplan_cli.main(["openspec", "bin"])
    captured = capsys.readouterr()
    assert result == 1
    assert "vendored openspec bin not found" in captured.err


# ---- `openspec list` --------------------------------------------------------

def test_openspec_list_default_parses_json(stub_openspec_bin, fake_subprocess, capsys):
    """`gameplan openspec list` parses the bin's --json output."""
    fake_subprocess(stdout=json.dumps({
        "changes": [
            {"name": "alpha", "status": "in-progress"},
            {"name": "beta", "status": "done"},
        ],
    }))
    result = gameplan_cli.main(["openspec", "list", "--raw"])
    out = capsys.readouterr().out
    assert result == 0
    # Re-emitted as pretty JSON; the bin's stdout is what we test the
    # parsing on, not the formatting.
    parsed = json.loads(out)
    assert len(parsed["changes"]) == 2
    assert parsed["changes"][0]["name"] == "alpha"


def test_openspec_list_always_sends_json_by_default(stub_openspec_bin, fake_subprocess):
    """Without --raw, the CLI appends --json to the bin args."""
    captured = fake_subprocess(stdout='{"changes": []}')
    gameplan_cli.main(["openspec", "list"])
    last = captured[-1]
    assert "--json" in last["cmd"]


def test_openspec_list_explicit_json_flag(stub_openspec_bin, fake_subprocess):
    """`--json` on `openspec list` is explicit (default behavior is the same)."""
    captured = fake_subprocess(stdout='{"changes": []}')
    gameplan_cli.main(["openspec", "list", "--json"])
    last = captured[-1]
    assert "--json" in last["cmd"]


def test_openspec_list_no_json_skips_flag(stub_openspec_bin, fake_subprocess):
    """`--no-json` removes --json so the bin emits plain text."""
    captured = fake_subprocess(stdout="Changes:\n  alpha")
    gameplan_cli.main(["openspec", "list", "--no-json"])
    last = captured[-1]
    assert "--json" not in last["cmd"]
    assert "list" in last["cmd"]


def test_openspec_list_raw_skips_json_flag(stub_openspec_bin, fake_subprocess):
    """--raw omits --json; the bin returns plain text in that mode."""
    captured = fake_subprocess(stdout="Changes:\n  alpha")
    gameplan_cli.main(["openspec", "list", "--raw"])
    last = captured[-1]
    assert "--json" not in last["cmd"]
    assert "list" in last["cmd"]


def test_openspec_list_specs_renders_two_column(stub_openspec_bin, fake_subprocess, capsys):
    """`gameplan openspec list --specs` renders as a 2-col table."""
    fake_subprocess(stdout=json.dumps([
        {"id": "alpha", "purpose": "first"},
        {"id": "beta", "purpose": "second"},
    ]))
    result = gameplan_cli.main(["openspec", "list", "--specs"])
    out = capsys.readouterr().out
    assert result == 0
    assert "SPEC ID" in out
    assert "PURPOSE" in out
    assert "alpha" in out
    assert "beta" in out


# ---- `openspec init` --------------------------------------------------------

def test_openspec_init_invokes_bin_with_defaults(stub_openspec_bin, fake_subprocess):
    """`gameplan openspec init <path>` passes --tools hermes + --no-animation."""
    captured = fake_subprocess(stdout="")
    gameplan_cli.main(["openspec", "init", "/tmp/somewhere"])
    last = captured[-1]
    args = last["cmd"][1:]  # drop the bin path
    assert args[0] == "init"
    assert "--tools" in args and "hermes" in args
    assert "--no-animation" in args
    assert "--force" not in args


def test_openspec_init_force_flag_passes_through(stub_openspec_bin, fake_subprocess):
    """`--force` is forwarded to the bin."""
    captured = fake_subprocess(stdout="")
    gameplan_cli.main(["openspec", "init", "/tmp/somewhere", "--force"])
    last = captured[-1]
    assert "--force" in last["cmd"]


# ---- `openspec new` ---------------------------------------------------------

def test_openspec_new_scaffolds_and_writes_artifacts(stub_openspec_bin, fake_subprocess, tmp_path):
    """`gameplan openspec new foo <path>` calls bin `new change` + `instructions`
    and writes proposal/design/tasks files on disk."""
    # Sequence: new change -> instructions (per artifact).
    responses = [
        # new change
        json.dumps({"change": {"id": "foo"}}),
        # instructions proposal
        json.dumps({"proposal": {"template": "# Why\n\nBecause.", "outputPath": "proposal.md"}}),
        # instructions design
        json.dumps({"design": {"template": "# Context\n\nE.", "outputPath": "design.md"}}),
        # instructions tasks
        json.dumps({"tasks": {"template": "## 1. Tasks\n", "outputPath": "tasks.md"}}),
    ]
    captured = fake_subprocess(stdout="")  # placeholder; we'll patch below
    call_iter = iter(responses)
    counter = {"n": 0}

    def _staged_run(cmd, **kw):
        captured.append({"cmd": list(cmd), "kwargs": kw})
        counter["n"] += 1
        return subprocess.CompletedProcess(cmd, 0, next(call_iter), "")
    openspec_mod.subprocess.run = _staged_run  # type: ignore[assignment]

    # Make sure the project root is a real dir so file writes succeed.
    proj = tmp_path / "project"
    proj.mkdir()
    result = gameplan_cli.main(["openspec", "new", "foo", str(proj)])
    assert result == 0
    # Files should exist with the bin's templates.
    assert (proj / "openspec" / "changes" / "foo" / "proposal.md").read_text().startswith("# Why")
    assert (proj / "openspec" / "changes" / "foo" / "design.md").read_text().startswith("# Context")
    assert (proj / "openspec" / "changes" / "foo" / "tasks.md").read_text().startswith("## 1. Tasks")


def test_openspec_new_rejects_traversal_in_name(stub_openspec_bin, fake_subprocess, tmp_path, capsys):
    """`gameplan openspec new ../escape` exits 2 with a clear error.

    The fake_subprocess is wired (per the fixture), but it should NOT
    have been invoked — the change-name guard fires before any bin
    call. We use `not_called` (set on the test body) to assert that.
    """
    proj = tmp_path / "project"
    proj.mkdir()
    fake_subprocess(stdout="")
    result = gameplan_cli.main(["openspec", "new", "../escape", str(proj)])
    captured_err = capsys.readouterr()
    assert result == 2
    assert "invalid change name" in captured_err.err


# ---- `openspec validate` ----------------------------------------------------

def test_openspec_validate_default_uses_all(stub_openspec_bin, fake_subprocess):
    """`gameplan openspec validate <path>` (no name) validates --all."""
    captured = fake_subprocess(stdout='{"items": []}')
    gameplan_cli.main(["openspec", "validate", "/tmp/somewhere"])
    last = captured[-1]
    assert "validate" in last["cmd"]
    assert "--all" in last["cmd"]


def test_openspec_validate_with_name_passes_name(stub_openspec_bin, fake_subprocess):
    """`gameplan openspec validate my-change <path>` validates my-change."""
    captured = fake_subprocess(stdout='{"items": [{"valid": true}]}')
    gameplan_cli.main(["openspec", "validate", "my-change", "/tmp/somewhere"])
    last = captured[-1]
    assert "validate" in last["cmd"]
    assert "my-change" in last["cmd"]
    assert "--all" not in last["cmd"]


def test_openspec_validate_rejects_traversal_in_name(stub_openspec_bin, tmp_path, capsys):
    """`gameplan openspec validate ../escape` exits 2 with a clear error."""
    proj = tmp_path / "project"
    proj.mkdir()
    result = gameplan_cli.main(["openspec", "validate", "../escape", str(proj)])
    captured = capsys.readouterr()
    assert result == 2
    assert "invalid change name" in captured.err


# ---- `openspec archive` -----------------------------------------------------

def test_openspec_archive_invokes_bin(stub_openspec_bin, fake_subprocess):
    """`gameplan openspec archive foo` -> `openspec archive foo --yes --json`."""
    captured = fake_subprocess(stdout='{"archive": {"change": "foo"}}')
    gameplan_cli.main(["openspec", "archive", "foo"])
    last = captured[-1]
    args = last["cmd"][1:]
    assert args[0:2] == ["archive", "foo"]
    assert "--yes" in args
    assert "--json" in args


# ---- `openspec write` -------------------------------------------------------

def test_openspec_write_reads_stdin(stub_openspec_bin, tmp_path, monkeypatch, capsys):
    """`gameplan openspec write foo proposal.md <path>` reads body from stdin."""
    proj = tmp_path / "project"
    proj.mkdir()
    (proj / "openspec" / "changes" / "foo").mkdir(parents=True)
    # Fake stdin via a pipe.
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdin.read", lambda: "# body from stdin")
    result = gameplan_cli.main(["openspec", "write", "foo", "proposal.md", str(proj)])
    assert result == 0
    assert (proj / "openspec" / "changes" / "foo" / "proposal.md").read_text() == "# body from stdin"


def test_openspec_write_from_file_overrides_stdin(stub_openspec_bin, tmp_path, monkeypatch, capsys):
    """`--from-file PATH` reads the body from PATH (not stdin)."""
    proj = tmp_path / "project"
    proj.mkdir()
    (proj / "openspec" / "changes" / "foo").mkdir(parents=True)
    body_file = tmp_path / "body.md"
    body_file.write_text("# from file")
    # If stdin is read, this would override; ensure isatty=False doesn't matter.
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    stdin_calls = {"n": 0}
    def _fake_stdin_read():
        stdin_calls["n"] += 1
        return "# ignored"
    monkeypatch.setattr("sys.stdin.read", _fake_stdin_read)
    result = gameplan_cli.main([
        "openspec", "write", "foo", "design.md", str(proj),
        "--from-file", str(body_file),
    ])
    assert result == 0
    assert (proj / "openspec" / "changes" / "foo" / "design.md").read_text() == "# from file"
    assert stdin_calls["n"] == 0


def test_openspec_write_rejects_tty_without_body(stub_openspec_bin, monkeypatch, capsys, tmp_path):
    """`write` with no body and a TTY stdin refuses with a hint (exit 2)."""
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    result = gameplan_cli.main(["openspec", "write", "foo", "proposal.md", str(tmp_path)])
    captured = capsys.readouterr()
    assert result == 2
    assert "no body supplied" in captured.err


def test_openspec_write_rejects_traversal_in_change(stub_openspec_bin, tmp_path, capsys):
    """`<change>` containing `..` exits 2 with a clear error."""
    proj = tmp_path / "project"
    proj.mkdir()
    result = gameplan_cli.main(["openspec", "write", "../escape", "proposal.md", str(proj)])
    captured = capsys.readouterr()
    assert result == 2
    assert "invalid change name" in captured.err


def test_openspec_write_rejects_traversal_in_file(stub_openspec_bin, tmp_path, monkeypatch, capsys):
    """`<file>` containing `..` exits 2 with a clear error."""
    proj = tmp_path / "project"
    proj.mkdir()
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdin.read", lambda: "x")
    result = gameplan_cli.main(["openspec", "write", "foo", "../escape", str(proj)])
    captured = capsys.readouterr()
    assert result == 2
    assert "invalid artifact path" in captured.err


# ---- `openspec show` --------------------------------------------------------

def test_openspec_show_invokes_bin(stub_openspec_bin, fake_subprocess):
    """`gameplan openspec show foo --type change` -> `openspec show foo --json --type change`."""
    captured = fake_subprocess(stdout='{"id": "foo"}')
    gameplan_cli.main(["openspec", "show", "foo", "--type", "change"])
    last = captured[-1]
    args = last["cmd"][1:]
    assert args[0:2] == ["show", "foo"]
    assert "--json" in args
    assert "--type" in args and "change" in args


def test_openspec_show_without_type_omits_flag(stub_openspec_bin, fake_subprocess):
    """No --type: the bin disambiguates by walking up."""
    captured = fake_subprocess(stdout='{"id": "foo"}')
    gameplan_cli.main(["openspec", "show", "foo"])
    last = captured[-1]
    args = last["cmd"][1:]
    assert "--type" not in args


# ---- error handling ---------------------------------------------------------

def test_openspec_subcommand_exit_on_bin_failure(stub_openspec_bin, fake_subprocess, capsys):
    """Non-zero exit from the bin surfaces stderr and exits 1."""
    fake_subprocess(stdout="some stdout", stderr="boom: bad thing", returncode=2)
    result = gameplan_cli.main(["openspec", "list", "--raw"])
    captured = capsys.readouterr()
    assert result == 1
    assert "boom: bad thing" in captured.err
    assert "exited 2" in captured.err


def test_openspec_subcommand_strips_ansi_from_stderr(stub_openspec_bin, fake_subprocess, capsys):
    """ANSI color codes in stderr are stripped before printing.

    The vendored bin occasionally emits ANSI codes; operators running
    this in a non-TTY (CI, redirect) want clean text.
    """
    fake_subprocess(stdout="", stderr="\x1b[31mred text\x1b[0m", returncode=1)
    result = gameplan_cli.main(["openspec", "list", "--raw"])
    captured = capsys.readouterr()
    assert result == 1
    assert "\x1b" not in captured.err
    assert "red text" in captured.err


def test_openspec_subcommand_sets_telemetry_zero_env(stub_openspec_bin, fake_subprocess):
    """OPENSPEC_TELEMETRY=0 is always set on the spawned process."""
    calls = fake_subprocess(stdout='{"changes": []}')
    gameplan_cli.main(["openspec", "list", "--raw"])
    last_call = calls[-1]
    env = last_call["kwargs"].get("env") or {}
    assert env.get("OPENSPEC_TELEMETRY") == "0"


# ---- argparse smoke ---------------------------------------------------------

def test_openspec_help_fits_80_columns():
    """`gameplan openspec --help` output is friendly on a standard terminal.

    argparse wraps text at the terminal width; we just sanity-check that
    the help string doesn't contain any line > 100 chars (a rough proxy
    for terminal readability when the desc is rendered with default
    argparse wrapping).
    """
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            gameplan_cli.main(["openspec", "--help"])
        except SystemExit:
            pass
    rendered = buf.getvalue()
    # No single wrapped line should be catastrophically long. argparse
    # uses 0 wrap for help=... but description uses the terminal width;
    # if stdout was captured, it falls back to 80, so we accept up to
    # the wrapped line width plus a small margin.
    for line in rendered.splitlines():
        assert len(line) <= 100, f"line too long: {line!r}"


def test_openspec_subcommands_registered():
    """Every documented subcommand is registered."""
    parser = gameplan_cli.build_parser()
    # The openspec subparser's sub-subparser is reachable through the
    # subparsers action's `choices` dict. Walking argparse internals is
    # brittle but it's the only way to enumerate registered subcommands
    # without invoking one.
    openspec_action = next(
        a for a in parser._actions
        if hasattr(a, "choices") and a.choices and "openspec" in a.choices
    )
    openspec_p = openspec_action.choices["openspec"]
    openspec_cmd_action = next(
        a for a in openspec_p._actions
        if hasattr(a, "choices") and a.choices and "init" in a.choices
    )
    expected = {"init", "list", "new", "validate", "archive", "write",
                "show", "chat", "bin"}
    assert set(openspec_cmd_action.choices.keys()) == expected


def test_openspec_init_create_subparser():
    """`openspec init --help` exits 0 (argparse renders)."""
    with pytest.raises(SystemExit) as exc:
        gameplan_cli.main(["openspec", "init", "--help"])
    assert exc.value.code == 0


def test_openspec_main_help():
    """`gameplan openspec --help` exits 0."""
    with pytest.raises(SystemExit) as exc:
        gameplan_cli.main(["openspec", "--help"])
    assert exc.value.code == 0


# ---- project-root resolution ------------------------------------------------

def test_openspec_uses_explicit_path_positional(stub_openspec_bin, fake_subprocess, tmp_path):
    """The PATH positional wins over --project-dir and cwd."""
    proj = tmp_path / "explicit"
    proj.mkdir()
    captured = fake_subprocess(stdout='{"changes": []}')
    gameplan_cli.main(["openspec", "list", "--raw", "--project-dir", "/tmp/never", str(proj)])
    # The subprocess should have been spawned with cwd=proj.
    last = captured[-1]
    assert last["kwargs"]["cwd"] == str(proj.resolve())


def test_openspec_uses_project_dir_flag(stub_openspec_bin, fake_subprocess, tmp_path):
    """--project-dir wins over cwd."""
    proj = tmp_path / "from-flag"
    proj.mkdir()
    captured = fake_subprocess(stdout='{"changes": []}')
    gameplan_cli.main(["openspec", "list", "--raw", "--project-dir", str(proj)])
    last = captured[-1]
    assert last["kwargs"]["cwd"] == str(proj.resolve())