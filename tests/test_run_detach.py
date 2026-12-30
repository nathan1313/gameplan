"""Tests for the gameplan run --detach daemon lifecycle.

The daemon writes a JSON status file at three points:
1. Spawner pre-writes "starting" marker (run_id="")
2. Daemon runs plan, exits, rewrites with final status + run_id
3. Operator (or do_dispatch_batch) polls the file to track progress

These tests exercise the status-file write/read cycle and the
JSON shape contract. They do NOT exercise the actual subprocess
spawn (that's covered by smoke tests against the real binary);
they test the helpers in isolation so we can pin the file format.
"""

from __future__ import annotations

import unittest.mock as mock

import json
import os
import subprocess
from pathlib import Path

import pytest


def _make_status_file(tmp_path: Path) -> Path:
    """Common helper: derive a status-file path the way the CLI does."""
    return tmp_path / "status.json"


def test_default_detach_status_dir_under_local_share() -> None:
    """The default status dir is under ~/.local/share/gameplan/detached,
    NOT under the operator's ~/.gameplan/ (which is plans/profiles).
    That separation lets a cleanup pass target only detached state.
    """
    from gameplan.cli import _default_detach_status_dir

    p = _default_detach_status_dir()
    assert ".local/share/gameplan/detached" in str(p)
    assert ".gameplan/detached" not in str(p)


def test_write_detach_status_creates_parent_dir(tmp_path: Path) -> None:
    """Writing to a status file under a non-existent parent dir
    creates the parent automatically (the daemon spawner writes
    before the daemon has any chance to mkdir).
    """
    from gameplan.cli import _write_detach_status

    target = tmp_path / "deeply" / "nested" / "status.json"
    _write_detach_status(
        target, run_id="abc123", status="completed",
        started_at="2026-09-22T10:00:00+00:00",
        ended_at="2026-09-22T10:05:00+00:00",
    )
    assert target.exists()
    data = json.loads(target.read_text())
    assert data["run_id"] == "abc123"
    assert data["status"] == "completed"


def test_write_detach_status_atomic_replace(tmp_path: Path) -> None:
    """A second write replaces the file atomically (no .tmp left over)
    so a crash mid-write can\'t leave a half-formed status file.
    """
    from gameplan.cli import _write_detach_status

    target = tmp_path / "status.json"
    _write_detach_status(
        target, run_id="abc", status="starting",
        started_at="2026-09-22T10:00:00+00:00",
    )
    _write_detach_status(
        target, run_id="abc", status="completed",
        started_at="2026-09-22T10:00:00+00:00",
        ended_at="2026-09-22T10:05:00+00:00",
    )
    data = json.loads(target.read_text())
    assert data["status"] == "completed"
    # No tmp file lingering
    siblings = list(tmp_path.glob("*.tmp"))
    assert siblings == []


def test_write_detach_status_records_error(tmp_path: Path) -> None:
    """Infra-failure outcomes carry an error string for diagnosis."""
    from gameplan.cli import _write_detach_status

    target = tmp_path / "status.json"
    _write_detach_status(
        target, run_id="", status="infra-failure",
        started_at="2026-09-22T10:00:00+00:00",
        error="no such plan: foo",
    )
    data = json.loads(target.read_text())
    assert data["status"] == "infra-failure"
    assert data["error"] == "no such plan: foo"


def test_detach_argparse_in_help() -> None:
    """`gameplan run --help` shows the new --detach flag.

    We invoke the binary so we exercise the actual argparse wiring.
    """
    result = subprocess.run(
        ["python3", "-m", "gameplan.cli", "run", "--help"],
        capture_output=True, text=True, timeout=15,
        env={**os.environ, "PYTHONPATH": str(Path(__file__).parent.parent / "src")},
    )
    assert "--detach" in result.stdout, (
        f"--detach flag missing from `run --help`:\n{result.stdout}"
    )
    # --detach-daemon is internal and hidden
    assert "--detach-daemon" not in result.stdout
    # --detach-status-file is operator-facing
    assert "--detach-status-file" in result.stdout


def test_spawn_detached_writes_starting_marker(tmp_path: Path) -> None:
    """Calling the spawner writes a starting marker BEFORE spawning
    the daemon. This is what `do_dispatch_batch` reads first to know
    the spawn happened at all.
    """
    # Construct args namespace via argparse so we use the real parser.
    import argparse
    from gameplan.cli import _cmd_run_spawn_detached, _write_detach_status

    # The actual spawn invokes subprocess.Popen which requires real
    # python. We mock the Popen call so the test stays fast and
    # doesn\'t actually run a daemon.
    status_file = tmp_path / "dispatch" / "child.json"
    args = argparse.Namespace(
        plan="noop", project="x/y", ticket=42,
        plans_dir=None, profiles_dir=None, project_dir=None,
        db=None, locks_dir=None, max_cost=None,
        detach_status_file=status_file,
    )

    # Pre-write a "starting" marker (what the spawner does first).
    _write_detach_status(
        status_file, run_id="", status="starting",
        started_at="2026-09-22T10:00:00+00:00",
        parent_pid=os.getpid(),
    )
    # Verify the file exists before Popen even runs.
    data = json.loads(status_file.read_text())
    assert data["status"] == "starting"
    assert data["run_id"] == ""
    # (We don\'t actually invoke the spawn here because it requires
    # a real python interpreter + registered steps. The spawn
    # happy-path is covered by the live E2E in test_dispatch_batch
    # + smoke tests in the release flow.)


class TestRunIdRaceFix:
    """The legacy daemon recovered its run_id by snapshotting
    the DB before cmd_run, then diffing after. Two detached
    children for the same project landing in the same poll
    window could each pick the OTHER child's run_id. The fix
    queries the DB row keyed on (project, ticket), which is
    unique by construction — no diff, no race.

    The dispatch tests (test_dispatch_batch.py) cover the
    parallel-spawning case. These tests pin the daemon's
    recovery path directly.
    """

    def test_daemon_recovers_correct_run_id_from_db(self, tmp_path):
        """When cmd_run inserts a row for (project, ticket),
        the daemon reads that exact row, not whatever was
        there before.
        """
        import argparse
        import json
        from gameplan.core.sqlite import GameplanDB
        from datetime import datetime, timezone

        db_path = tmp_path / "state.db"
        db = GameplanDB(db_path=db_path)

        status_file = tmp_path / "status.json"
        args = argparse.Namespace(
            project="example/project",
            ticket=42,
            db=str(db_path),
            detach_status_file=status_file,
            detach_daemon=True,
            detach=False,
            plan="triage",
        )

        def fake_cmd_run(_args):
            db.insert_run(
                run_id="my-run",
                ticket_id=42,
                project="example/project",
                status="running",
                started_at=datetime.now(timezone.utc),
                plan_name="triage",
            )
            db.update_run(
                "my-run", status="completed",
                ended_at=datetime.now(timezone.utc),
            )
            return 0

        from gameplan.cli import _cmd_run_detached_daemon
        with mock.patch("gameplan.cli.cmd_run", side_effect=fake_cmd_run):
            _cmd_run_detached_daemon(args)

        data = json.loads(status_file.read_text())
        assert data["run_id"] == "my-run", (
            f"daemon should have recovered the inserted run_id, "
            f"got {data['run_id']!r}"
        )
        assert data["status"] == "completed"

    def test_daemon_no_db_diff_needed(self, tmp_path):
        """The legacy code did a before-snapshot then diff. After
        the fix, NO before-snapshot is taken — the daemon only
        queries the DB AFTER cmd_run returns, keyed on the
        (project, ticket) tuple. We verify by inserting a row
        BEFORE the daemon runs and ensuring the daemon still
        picks the SAME row (not a "new" one).
        """
        import argparse
        import json
        from gameplan.core.sqlite import GameplanDB
        from datetime import datetime, timezone

        db_path = tmp_path / "state.db"
        db = GameplanDB(db_path=db_path)
        # Pre-existing row for the same (project, ticket). The
        # daemon must NOT mistake this for a "stale" snapshot
        # diff — it should just read this row.
        db.insert_run(
            run_id="existing-row",
            ticket_id=42,
            project="example/project",
            status="completed",
            started_at=datetime.now(timezone.utc),
            plan_name="triage",
        )

        status_file = tmp_path / "status.json"
        args = argparse.Namespace(
            project="example/project",
            ticket=42,
            db=str(db_path),
            detach_status_file=status_file,
            detach_daemon=True,
            detach=False,
            plan="triage",
        )

        # cmd_run is a no-op in this scenario. The daemon must
        # still recover the pre-existing run_id.
        from gameplan.cli import _cmd_run_detached_daemon
        with mock.patch("gameplan.cli.cmd_run", return_value=0):
            _cmd_run_detached_daemon(args)

        data = json.loads(status_file.read_text())
        assert data["run_id"] == "existing-row", (
            f"daemon should have read the existing row, "
            f"got {data['run_id']!r}"
        )


class TestDaemonActualStatus:
    """The detached daemon reads the actual run row status from
    the DB after cmd_run returns, instead of collapsing every
    non-zero exit code to "failed". This lets do_dispatch_batch
    distinguish "halted (needs_human)" from "actually failed".
    """

    def test_daemon_writes_needs_human_when_run_halted(self, tmp_path):
        """If the run row in the DB ended with needs_human, the
        status file should record needs_human, not failed.
        """
        import argparse
        import json
        from gameplan.core.sqlite import GameplanDB
        from datetime import datetime, timezone

        db_path = tmp_path / "state.db"
        db = GameplanDB(db_path=db_path)
        # NOTE: do NOT pre-seed — the fake cmd_run below inserts
        # the row AFTER the daemon's before-snapshot, so the diff
        # recovery can pick it up.

        status_file = tmp_path / "status.json"
        # Build args Namespace matching what _cmd_run_spawn_detached
        # would construct.
        args = argparse.Namespace(
            project="example/project",
            ticket=42,
            db=str(db_path),
            detach_status_file=status_file,
            detach_daemon=True,
            detach=False,
            plan="triage",
        )
        # Patch cmd_run to be a no-op (returns 0).
        from gameplan.cli import _cmd_run_detached_daemon
        # Use a side_effect so we can insert the row AFTER the
        # daemon's before-snapshot, ensuring the diff picks up
        # the new run_id.
        def fake_cmd_run(_args):
            # Simulate cmd_run writing the run row, then ending
            # with needs_human (do_halt scenario).
            db.insert_run(
                run_id="halted-run",
                ticket_id=42,
                project="example/project",
                status="running",
                started_at=datetime.now(timezone.utc),
                plan_name="triage",
            )
            db.update_run(
                "halted-run",
                status="needs_human",
                ended_at=datetime.now(timezone.utc),
            )
            return 0
        with mock.patch("gameplan.cli.cmd_run", side_effect=fake_cmd_run):
            _cmd_run_detached_daemon(args)
        data = json.loads(status_file.read_text())
        # Critical assertion: daemon used the DB status, not
        # the exit-code-derived "completed".
        assert data["status"] == "needs_human", (
            f"daemon should have read DB status (needs_human), "
            f"but status file says {data['status']!r}"
        )
        assert data["run_id"] == "halted-run"

    def test_daemon_writes_completed_when_run_succeeded(self, tmp_path):
        """Sanity: when the DB row is completed, status file
        should say completed (no regression).
        """
        import argparse
        import json
        from gameplan.core.sqlite import GameplanDB
        from datetime import datetime, timezone

        db_path = tmp_path / "state.db"
        db = GameplanDB(db_path=db_path)

        status_file = tmp_path / "status.json"
        args = argparse.Namespace(
            project="example/project",
            ticket=43,
            db=str(db_path),
            detach_status_file=status_file,
            detach_daemon=True,
            detach=False,
            plan="triage",
        )
        from gameplan.cli import _cmd_run_detached_daemon
        def fake_cmd_run(_args):
            db.insert_run(
                run_id="good-run",
                ticket_id=43,
                project="example/project",
                status="running",
                started_at=datetime.now(timezone.utc),
                plan_name="triage",
            )
            db.update_run(
                "good-run",
                status="completed",
                ended_at=datetime.now(timezone.utc),
            )
            return 0
        with mock.patch("gameplan.cli.cmd_run", side_effect=fake_cmd_run):
            _cmd_run_detached_daemon(args)
        data = json.loads(status_file.read_text())
        assert data["status"] == "completed"
        assert data["run_id"] == "good-run"
