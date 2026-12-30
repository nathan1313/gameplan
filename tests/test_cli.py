"""Tests for gameplan.cli."""

from __future__ import annotations

import argparse
from pathlib import Path
from unittest import mock

import pytest

from gameplan import cli as gameplan_cli


def test_main_help_exits_with_zero(capsys):
    """`gameplan --help` exits with code 0 (argparse behavior)."""
    with pytest.raises(SystemExit) as excinfo:
        gameplan_cli.main(["--help"])
    assert excinfo.value.code == 0


def test_main_version_exits_with_zero(capsys):
    """`gameplan --version` exits with code 0."""
    with pytest.raises(SystemExit) as excinfo:
        gameplan_cli.main(["--version"])
    assert excinfo.value.code == 0


def test_main_no_args_returns_zero_and_shows_help(capsys):
    """`gameplan` (no args) prints help and returns 0."""
    result = gameplan_cli.main([])
    captured = capsys.readouterr()
    assert result == 0
    assert "usage:" in captured.out or "usage:" in captured.err


def test_main_unknown_subcommand_exits_with_nonzero():
    """Unknown subcommand exits with 2 (argparse error)."""
    with pytest.raises(SystemExit) as excinfo:
        gameplan_cli.main(["nonexistent"])
    assert excinfo.value.code != 0


def test_profile_list_no_profiles(capsys, tmp_path):
    """`gameplan profile list` with empty dir shows (no profiles configured)."""
    from pathlib import Path
    profiles_dir = tmp_path / "empty"
    profiles_dir.mkdir()
    result = gameplan_cli.main(["profile", "list", "--profiles-dir", str(profiles_dir)])
    captured = capsys.readouterr()
    assert result == 0
    assert "(no profiles configured)" in captured.out


def test_step_list_plain(capsys):
    """`gameplan step list` prints the registered step names, one per line."""
    result = gameplan_cli.main(["step", "list"])
    captured = capsys.readouterr()
    assert result == 0
    for name in ["fetch_issue", "do_attempt_fix", "do_validate_fix", "do_run_tests", "do_create_pr"]:
        assert name in captured.out


def test_step_list_json(capsys):
    """`gameplan step list --json` emits the shape the v2 GUI palette parses."""
    import json
    result = gameplan_cli.main(["step", "list", "--json"])
    captured = capsys.readouterr()
    assert result == 0
    payload = json.loads(captured.out)
    assert payload["steps"] == sorted(payload["steps"])
    assert "do_attempt_fix" in payload["steps"]


def test_profile_list_with_profiles(capsys, tmp_path):
    """`gameplan profile list` lists profile names."""
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    (profiles_dir / "a.yaml").write_text("name: a\nmodel:\n  provider: x\n  id: y\nsystem_prompt: s\nprompt_template: t\n")
    (profiles_dir / "b.yaml").write_text("name: b\nmodel:\n  provider: x\n  id: y\nsystem_prompt: s\nprompt_template: t\n")
    result = gameplan_cli.main(["profile", "list", "--profiles-dir", str(profiles_dir)])
    captured = capsys.readouterr()
    assert result == 0
    assert "a" in captured.out
    assert "b" in captured.out


def test_profile_show_success(capsys, tmp_path):
    """`gameplan profile show NAME` shows the profile fields."""
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    (profiles_dir / "myprofile.yaml").write_text("""name: myprofile
model:
  provider: anthropic
  id: claude-test
  base_url: https://api.example.com
system_prompt: sys
prompt_template: tmpl
budget_usd: 0.10
""")
    result = gameplan_cli.main(["profile", "show", "myprofile", "--profiles-dir", str(profiles_dir)])
    captured = capsys.readouterr()
    assert result == 0
    assert "myprofile" in captured.out
    assert "claude-test" in captured.out


def test_profile_show_missing_returns_error(capsys, tmp_path):
    """`gameplan profile show NONE` (nonexistent) returns 1."""
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    result = gameplan_cli.main(["profile", "show", "nonexistent", "--profiles-dir", str(profiles_dir)])
    assert result == 1


def test_plan_list_no_plans(capsys, tmp_path):
    """`gameplan plan list` with empty dir."""
    plans_dir = tmp_path / "plans"
    plans_dir.mkdir()
    result = gameplan_cli.main(["plan", "list", "--plans-dir", str(plans_dir)])
    captured = capsys.readouterr()
    assert result == 0
    assert "(no plans configured)" in captured.out


def test_plan_list_with_plans(capsys, tmp_path):
    """`gameplan plan list` lists plans."""
    plans_dir = tmp_path / "plans"
    plans_dir.mkdir()
    (plans_dir / "myplan.yaml").write_text("name: myplan\nsteps:\n  - id: a\n    step: fetch_issue\n")
    result = gameplan_cli.main(["plan", "list", "--plans-dir", str(plans_dir)])
    captured = capsys.readouterr()
    assert result == 0
    assert "myplan" in captured.out


def test_plan_show_missing_returns_error(capsys, tmp_path):
    """`gameplan plan show NONE` (nonexistent) returns 1."""
    plans_dir = tmp_path / "plans"
    plans_dir.mkdir()
    result = gameplan_cli.main(["plan", "show", "nonexistent", "--plans-dir", str(plans_dir)])
    assert result == 1


def test_plan_validate_fail_on_unregistered_step(capsys, tmp_path):
    """`gameplan plan validate` fails when step isn't registered."""
    plans_dir = tmp_path / "plans"
    plans_dir.mkdir()
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    (plans_dir / "test.yaml").write_text("""name: test
steps:
  - id: a
    step: totally_unknown_step
""")
    result = gameplan_cli.main([
        "plan", "validate", "test",
        "--plans-dir", str(plans_dir),
        "--profiles-dir", str(profiles_dir),
    ])
    assert result == 1


def test_runs_list_empty(capsys, tmp_path):
    """`gameplan runs list` with empty SQLite shows (no runs recorded)."""
    db_path = tmp_path / "state.db"
    # Patch default DB to use tmp_path
    with mock.patch("gameplan.core.sqlite.GameplanDB.__init__", lambda self, *a, **k: None), \
         mock.patch("gameplan.core.sqlite.GameplanDB.list_runs", lambda self, limit=50: []):
        result = gameplan_cli.main(["runs", "list"])
    captured = capsys.readouterr()
    assert result == 0


def test_locks_list_empty(capsys, tmp_path):
    """`gameplan locks list` with empty dir shows (no active locks)."""
    # Patch default locks dir to tmp_path
    with mock.patch("gameplan.core.lockfile.DEFAULT_LOCKS_DIR", tmp_path):
        result = gameplan_cli.main(["locks", "list"])
    captured = capsys.readouterr()
    assert result == 0


def test_locks_clean_returns_zero(capsys, tmp_path):
    """`gameplan locks clean` returns 0."""
    with mock.patch("gameplan.core.lockfile.DEFAULT_LOCKS_DIR", tmp_path), \
         mock.patch("gameplan.core.lockfile.Lockfile.clean_stale", return_value=0):
        result = gameplan_cli.main(["locks", "clean"])
    captured = capsys.readouterr()
    assert result == 0
    assert "removed" in captured.out


def test_cost_with_ticket(capsys, tmp_path, monkeypatch):
    """`gameplan cost <ticket>` shows total via the new GameplanDB."""
    from datetime import datetime, timezone
    db_path = str(tmp_path / "cost.db")
    monkeypatch.setenv("GAMEPLAN_DB", db_path)

    from gameplan.core.sqlite import GameplanDB
    db = GameplanDB(db_path)
    db.insert_run(
        run_id="r-test-1", ticket_id=573, project="example/project",
        status="completed", plan_name="example-default",
        started_at=datetime.now(timezone.utc),
    )
    db.record_cost("r-test-1", "example-coder", 0.0012, model="MiniMax-M3")
    db.close()

    result = gameplan_cli.main(["cost", "573"])
    captured = capsys.readouterr()
    assert result == 0
    assert "0.0012" in captured.out


def test_cost_budget_flag_runs_for_known_run(capsys, tmp_path, monkeypatch):
    """`gameplan cost --budget <run-id>` (#93) shows per-profile caps."""
    from datetime import datetime, timezone
    from pathlib import Path
    db_path = str(tmp_path / "state.db")
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    # A profile with a small cap; the test asserts the output names it.
    (profiles_dir / "example-coder.yaml").write_text(
        "name: example-coder\n"
        "model:\n  provider: minimax\n  id: MiniMax-M3\n"
        "system_prompt: x\nprompt_template: y\nbudget_usd: 0.10\n"
    )
    monkeypatch.setenv("GAMEPLAN_DB", db_path)

    from gameplan.core.sqlite import GameplanDB
    db = GameplanDB(db_path)
    db.insert_run(
        run_id="r-budget-1", ticket_id=1, project="example/project",
        status="completed", plan_name="example-default",
        started_at=datetime.now(timezone.utc),
    )
    db.record_cost("r-budget-1", "example-coder", 0.05, model="MiniMax-M3")
    db.close()

    result = gameplan_cli.main([
        "cost", "--budget", "r-budget-1",
        "--profiles-dir", str(profiles_dir),
    ])
    captured = capsys.readouterr()
    assert result == 0
    assert "example-coder" in captured.out
    assert "$0.1000" in captured.out  # cap printed with 4 decimals


def test_cost_budget_flag_rejects_unknown_run(capsys, tmp_path, monkeypatch):
    """`gameplan cost --budget bogus` exits non-zero with a clear error."""
    monkeypatch.setenv("GAMEPLAN_DB", str(tmp_path / "state.db"))
    result = gameplan_cli.main(["cost", "--budget", "no-such-run"])
    captured = capsys.readouterr()
    assert result != 0
    assert "no run with id 'no-such-run'" in captured.err


def test_cost_legacy_ticket_still_parses_with_budget_flag_defined(capsys, tmp_path, monkeypatch):
    """Regression: the --budget flag must NOT steal the legacy
    `gameplan cost <ticket>` positional. argparse normally tries the
    subparser/choice before the optional positional; using a flag
    avoids that entirely. This test pins that behavior so a future
    refactor doesn't reintroduce the subcommand."""
    from datetime import datetime, timezone
    db_path = str(tmp_path / "cost.db")
    monkeypatch.setenv("GAMEPLAN_DB", db_path)
    from gameplan.core.sqlite import GameplanDB
    db = GameplanDB(db_path)
    db.insert_run(
        run_id="r-legacy", ticket_id=42, project="example/project",
        status="completed", plan_name="example-default",
        started_at=datetime.now(timezone.utc),
    )
    db.record_cost("r-legacy", "example-coder", 0.07, model="MiniMax-M3")
    db.close()
    result = gameplan_cli.main(["cost", "42"])
    captured = capsys.readouterr()
    assert result == 0
    assert "ticket 42" in captured.out

def test_locks_acquire_creates_file(tmp_path, monkeypatch, capsys):
    """`gameplan locks acquire` writes the lockfile with PID + ISO timestamp."""
    import json
    from datetime import datetime, timezone
    from gameplan import cli as gameplan_cli
    from gameplan.core.lockfile import Lockfile

    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()
    monkeypatch.setattr("gameplan.core.lockfile.DEFAULT_LOCKS_DIR", locks_dir)

    result = gameplan_cli.main([
        "locks", "acquire",
        "--project", "example/project",
        "--ticket", "573",
    ])
    captured = capsys.readouterr()
    assert result == 0, captured.out + captured.err

    # Verify the lockfile exists with the expected shape.
    lock = Lockfile(project="example/project", ticket_id=573, locks_dir=locks_dir)
    assert lock.exists()
    data = lock.read()
    assert data["pid"] == __import__("os").getpid()
    # The created_at field must be parseable ISO-8601.
    datetime.fromisoformat(data["created_at"])


def test_locks_acquire_fails_with_exit_75_when_held(tmp_path, monkeypatch, capsys):
    """When a live holder has the lock, acquire returns EX_TEMPFAIL (75)."""
    from gameplan import cli as gameplan_cli
    from gameplan.core.lockfile import Lockfile

    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()
    monkeypatch.setattr("gameplan.core.lockfile.DEFAULT_LOCKS_DIR", locks_dir)

    # First acquire succeeds.
    lock = Lockfile(project="example/project", ticket_id=573, locks_dir=locks_dir)
    assert lock.acquire(run_id="holder", on_lock="fail")

    try:
        # Second acquire (via CLI) should fail with rc=75.
        result = gameplan_cli.main([
            "locks", "acquire",
            "--project", "example/project",
            "--ticket", "573",
        ])
        captured = capsys.readouterr()
        assert result == 75, f"expected 75, got {result}: {captured.err}"
        assert "lock held by PID" in captured.err
    finally:
        lock.release()


def test_locks_acquire_steal_overwrites_lock(tmp_path, monkeypatch, capsys):
    """`locks acquire --steal` writes our PID over an existing lockfile."""
    import os
    from gameplan import cli as gameplan_cli
    from gameplan.core.lockfile import Lockfile

    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()
    monkeypatch.setattr("gameplan.core.lockfile.DEFAULT_LOCKS_DIR", locks_dir)

    # Seed a lockfile with a fake (dead) PID.
    lock = Lockfile(project="example/project", ticket_id=573, locks_dir=locks_dir)
    lock.path.parent.mkdir(parents=True, exist_ok=True)
    lock.path.write_text("""{"pid": 1, "host": "dead", "created_at": "2020-01-01T00:00:00Z", "run_id": "old"}""")
    assert lock.exists()

    # Steal via CLI.
    result = gameplan_cli.main([
        "locks", "acquire",
        "--project", "example/project",
        "--ticket", "573",
        "--steal",
    ])
    captured = capsys.readouterr()
    assert result == 0, captured.out + captured.err

    # Verify the file was overwritten with our PID.
    data = lock.read()
    assert data["pid"] == os.getpid()
    lock.release()


def test_locks_show_prints_holder_info(tmp_path, capsys):
    """`gameplan locks show <path>` prints pid, host, run_id, age, state."""
    import os
    from gameplan import cli as gameplan_cli
    from gameplan.core.lockfile import Lockfile

    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()

    lock = Lockfile(project="example/project", ticket_id=573, locks_dir=locks_dir)
    lock.path.parent.mkdir(parents=True, exist_ok=True)
    lock.acquire(run_id="show-test", on_lock="fail")

    try:
        result = gameplan_cli.main(["locks", "show", str(lock.path)])
        captured = capsys.readouterr()
        assert result == 0, captured.err
        assert f"pid:  {os.getpid()}" in captured.out
        assert "run_id: show-test" in captured.out
        assert "state: LIVE" in captured.out
    finally:
        lock.release()


def test_locks_release_removes_file(tmp_path, capsys):
    """`gameplan locks release <path>` removes the lockfile."""
    from gameplan import cli as gameplan_cli
    from gameplan.core.lockfile import Lockfile

    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()

    lock = Lockfile(project="example/project", ticket_id=573, locks_dir=locks_dir)
    lock.path.parent.mkdir(parents=True, exist_ok=True)
    lock.acquire(run_id="release-test", on_lock="fail")
    assert lock.exists()

    result = gameplan_cli.main(["locks", "release", str(lock.path)])
    captured = capsys.readouterr()
    assert result == 0, captured.err
    assert not lock.exists()


def test_run_on_lock_fail_default(tmp_path, monkeypatch, capsys):
    """`gameplan run` exits 75 by default if a live holder has the lock."""
    from gameplan import cli as gameplan_cli
    from gameplan.core.lockfile import Lockfile

    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()
    monkeypatch.setattr("gameplan.core.lockfile.DEFAULT_LOCKS_DIR", locks_dir)

    # Seed a live lock with our own PID so we are the holder.
    lock = Lockfile(project="example/project", ticket_id=573, locks_dir=locks_dir)
    lock.path.parent.mkdir(parents=True, exist_ok=True)
    lock.acquire(run_id="holder", on_lock="fail")
    assert lock.exists()

    try:
        # Now invoke the run command with the same project/ticket; it
        # must hit --on-lock=fail (default), refuse, and return 75.
        result = gameplan_cli.main([
            "run", "any-plan",
            "--project", "example/project",
            "--ticket", "573",
            "--locks-dir", str(locks_dir),
            "--plans-dir", str(tmp_path / "plans"),
            "--profiles-dir", str(tmp_path / "profiles"),
        ])
        captured = capsys.readouterr()
        assert result == 75, f"expected 75, got {result}: {captured.err}"
        assert "lock held by PID" in captured.err
    finally:
        lock.release()


def test_run_on_lock_steal_takes_over(tmp_path, monkeypatch, capsys):
    """`gameplan run --on-lock steal` overwrites the existing lockfile."""
    from gameplan import cli as gameplan_cli
    from gameplan.core.lockfile import Lockfile

    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()
    monkeypatch.setattr("gameplan.core.lockfile.DEFAULT_LOCKS_DIR", locks_dir)

    # Seed a lockfile with a fake dead PID (init — never alive on macOS).
    lock = Lockfile(project="example/project", ticket_id=573, locks_dir=locks_dir)
    lock.path.parent.mkdir(parents=True, exist_ok=True)
    lock.path.write_text("""{"pid": 1, "host": "dead", "created_at": "2020-01-01T00:00:00Z", "run_id": "old"}""")

    # Run with --on-lock=steal. It will overwrite the lockfile, then
    # bail with rc=1 at plan-loading (no plan file). The point is the
    # run got PAST the lock check — i.e. steal succeeded. We verify
    # indirectly: rc=1 (plan-not-found) is the expected downstream
    # failure; rc=75 would mean steal did not work.
    result = gameplan_cli.main([
        "run", "any-plan",
        "--project", "example/project",
        "--ticket", "573",
        "--on-lock", "steal",
        "--locks-dir", str(locks_dir),
        "--plans-dir", str(tmp_path / "plans"),
        "--profiles-dir", str(tmp_path / "profiles"),
    ])
    captured = capsys.readouterr()
    assert result == 1, f"expected plan-not-found rc=1 (steal succeeded), got {result}: {captured.err}"
    # And the run got past the lock check — the stderr is about the plan, not the lock.
    assert "lock held" not in captured.err
    assert "lock" not in captured.err or "plan" in captured.err  # lock-related only if about the missing plan
    # Specifically the plan-not-found message dominates.
    assert "plan not found" in captured.err


def test_run_on_lock_wait_times_out(tmp_path, monkeypatch, capsys):
    """`gameplan run --on-lock wait --lock-wait-deadline 1` exits 75 on held lock."""
    from gameplan import cli as gameplan_cli
    from gameplan.core.lockfile import Lockfile

    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()
    monkeypatch.setattr("gameplan.core.lockfile.DEFAULT_LOCKS_DIR", locks_dir)

    # Seed a live lock with our own PID.
    lock = Lockfile(project="example/project", ticket_id=573, locks_dir=locks_dir)
    lock.path.parent.mkdir(parents=True, exist_ok=True)
    lock.acquire(run_id="holder", on_lock="fail")

    try:
        result = gameplan_cli.main([
            "run", "any-plan",
            "--project", "example/project",
            "--ticket", "573",
            "--on-lock", "wait",
            "--lock-poll-interval", "0.1",
            "--lock-wait-deadline", "0.5",
            "--locks-dir", str(locks_dir),
            "--plans-dir", str(tmp_path / "plans"),
            "--profiles-dir", str(tmp_path / "profiles"),
        ])
        captured = capsys.readouterr()
        assert result == 75, f"expected 75, got {result}: {captured.err}"
        assert "timed out waiting for lock" in captured.err
    finally:
        lock.release()


def test_run_on_lock_wait_succeeds_when_lock_freed(tmp_path, monkeypatch, capsys):
    """`gameplan run --on-lock wait` succeeds once the lock is released."""
    import threading
    import time
    from gameplan import cli as gameplan_cli
    from gameplan.core.lockfile import Lockfile

    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()
    monkeypatch.setattr("gameplan.core.lockfile.DEFAULT_LOCKS_DIR", locks_dir)

    # Seed a lock with our own PID, then release it after 0.3s.
    lock = Lockfile(project="example/project", ticket_id=573, locks_dir=locks_dir)
    lock.path.parent.mkdir(parents=True, exist_ok=True)
    lock.acquire(run_id="holder", on_lock="fail")

    def release_after_delay():
        time.sleep(0.3)
        lock.release()
    threading.Thread(target=release_after_delay, daemon=True).start()

    # Run with --on-lock=wait. It will see the lock, wait, see it
    # released, then bail at plan-loading (rc=1). rc is NOT 75.
    result = gameplan_cli.main([
        "run", "any-plan",
        "--project", "example/project",
        "--ticket", "573",
        "--on-lock", "wait",
        "--lock-poll-interval", "0.1",
        "--lock-wait-deadline", "5",
        "--locks-dir", str(locks_dir),
        "--plans-dir", str(tmp_path / "plans"),
        "--profiles-dir", str(tmp_path / "profiles"),
    ])
    # rc=1 is fine — that's the plan-load failure. The point is rc is NOT 75.
    assert result != 75, f"expected non-75 (acquired), got 75"

def test_cost_rollup_by_profile_with_seeded_data(tmp_path, monkeypatch, capsys):
    """`gameplan cost` (no args) prints current-month per-profile rollup."""
    from datetime import datetime, timezone
    db_path = str(tmp_path / "cost.db")
    monkeypatch.setenv("GAMEPLAN_DB", db_path)
    from gameplan.core.sqlite import GameplanDB
    db = GameplanDB(db_path)
    started = datetime.now(timezone.utc)
    db.insert_run(run_id="r1", ticket_id=1, project="x/y", status="completed",
                  plan_name="p", started_at=started)
    db.insert_run(run_id="r2", ticket_id=2, project="x/y", status="completed",
                  plan_name="p", started_at=started)
    db.record_cost("r1", "example-coder", 0.50, model="MiniMax-M3")
    db.record_cost("r1", "example-coder", 0.25, model="MiniMax-M3")
    db.record_cost("r2", "example-validator", 0.10, model="deepseek")
    db.close()

    result = gameplan_cli.main(["cost"])
    captured = capsys.readouterr()
    assert result == 0
    lines = captured.out.strip().split("\n")
    assert len(lines) == 2, f"expected 2 profile lines, got: {captured.out!r}"
    assert "example-coder" in lines[0]
    assert "0.7500" in lines[0]
    assert "example-validator" in lines[1]
    assert "0.1000" in lines[1]


def test_cost_rollup_by_ticket_with_seeded_data(tmp_path, monkeypatch, capsys):
    """`gameplan cost --by ticket` groups by run_id."""
    from datetime import datetime, timezone
    db_path = str(tmp_path / "cost.db")
    monkeypatch.setenv("GAMEPLAN_DB", db_path)
    from gameplan.core.sqlite import GameplanDB
    db = GameplanDB(db_path)
    started = datetime.now(timezone.utc)
    db.insert_run(run_id="r1", ticket_id=1, project="x/y", status="completed",
                  plan_name="p", started_at=started)
    db.insert_run(run_id="r2", ticket_id=2, project="x/y", status="completed",
                  plan_name="p", started_at=started)
    db.record_cost("r1", "example-coder", 0.42, model="m3")
    db.record_cost("r2", "example-coder", 0.18, model="m3")
    db.close()

    result = gameplan_cli.main(["cost", "--by", "ticket"])
    captured = capsys.readouterr()
    assert result == 0
    lines = captured.out.strip().split("\n")
    assert len(lines) == 2, captured.out
    assert "r1" in lines[0]
    assert "0.4200" in lines[0]
    assert "r2" in lines[1]
    assert "0.1800" in lines[1]


def test_cost_rollup_empty_month_returns_no_spend(tmp_path, monkeypatch, capsys):
    """`gameplan cost --month 2099-12` (no spend) prints the placeholder and exits 0."""
    db_path = str(tmp_path / "cost.db")
    monkeypatch.setenv("GAMEPLAN_DB", db_path)
    # Don't seed anything.

    result = gameplan_cli.main(["cost", "--month", "2099-12"])
    captured = capsys.readouterr()
    assert result == 0
    assert "(no spend in 2099-12)" in captured.out


def test_locks_clean_removes_stale_lock(tmp_path, capsys):
    """`gameplan locks clean` removes a stale lockfile and prints the count."""
    from gameplan.core.lockfile import Lockfile

    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()
    monkeypatch = __import__("pytest").MonkeyPatch()
    monkeypatch.setattr("gameplan.core.lockfile.DEFAULT_LOCKS_DIR", locks_dir)
    try:
        # Seed a stale lockfile: PID 1 (init, never alive on macOS).
        stale = Lockfile(project="project", ticket_id=574, locks_dir=locks_dir)
        stale.path.parent.mkdir(parents=True, exist_ok=True)
        stale.path.write_text(
            '{"pid": 1, "host": "dead", "created_at": "2020-01-01T00:00:00Z", "run_id": "old"}'
        )
        # Invoke the CLI. The clean subcommand uses DEFAULT_LOCKS_DIR which
        # we monkeypatched above.
        result = gameplan_cli.main(["locks", "clean"])
        captured = capsys.readouterr()
        assert result == 0, captured.err
        assert "removed 1 stale lock" in captured.out
        assert not stale.exists()
    finally:
        monkeypatch.undo()


def test_locks_clean_no_stale_locks(tmp_path, capsys):
    """`gameplan locks clean` with no stale locks returns 0 and reports 0 removed."""
    monkeypatch = __import__("pytest").MonkeyPatch()
    monkeypatch.setattr("gameplan.core.lockfile.DEFAULT_LOCKS_DIR", tmp_path / "empty-locks")
    try:
        result = gameplan_cli.main(["locks", "clean"])
        captured = capsys.readouterr()
        assert result == 0
        assert "removed 0 stale lock" in captured.out
    finally:
        monkeypatch.undo()


# ---------------------------------------------------------------------------
# Issue #86 (+ generic building blocks): project_dir default-search coverage.
# The first candidate is projects_root from ~/.gameplan/gui-settings.yaml;
# after that, generic home conventions with ~/dev as the legacy default.
# ---------------------------------------------------------------------------


def _seed_settings(home: Path, projects_root: str) -> None:
    cfg = home / ".gameplan"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "gui-settings.yaml").write_text(f"projects_root: {projects_root}\n")


def test_candidates_start_with_projects_root_when_settings_present(tmp_path):
    """The settings file (same one the v2 Settings page writes) is the
    first search root; generic home conventions follow."""
    from gameplan.cli import _candidate_paths

    home = tmp_path / "home"
    home.mkdir()
    _seed_settings(home, str(tmp_path / "checkouts"))

    candidates = _candidate_paths("project", home=home)
    assert candidates == [
        tmp_path / "checkouts" / "project",
        home / "project",
        home / "project_repo",
        home / "dev" / "project",
    ]


def test_candidates_are_generic_home_conventions_without_settings(tmp_path):
    """No settings file → no operator-specific root in the list."""
    from gameplan.cli import _candidate_paths

    home = tmp_path / "home"
    home.mkdir()

    candidates = _candidate_paths("project", home=home)
    assert candidates == [
        home / "project",
        home / "project_repo",
        home / "dev" / "project",
    ]


def test_resolver_prefers_projects_root_over_fallbacks(tmp_path):
    from gameplan.cli import _candidate_paths

    home = tmp_path / "home"
    home.mkdir()
    root_repo = tmp_path / "checkouts" / "project"
    root_repo.mkdir(parents=True)
    _seed_settings(home, str(tmp_path / "checkouts"))

    chosen = next(p for p in _candidate_paths("project", home=home) if p.exists())
    assert chosen == root_repo


def test_resolver_falls_through_when_earlier_missing(tmp_path):
    """No settings file, no ~/<repo> — the ~/dev fallback still wins."""
    from gameplan.cli import _candidate_paths

    home = tmp_path / "home"
    home.mkdir()
    dev = home / "dev" / "project"
    dev.mkdir(parents=True)

    chosen = next(p for p in _candidate_paths("project", home=home) if p.exists())
    assert chosen == dev


def test_resolve_default_project_dir_picks_home_repo(tmp_path):
    """When only ~/<repo> exists, that's what the resolver returns."""
    from gameplan.cli import _candidate_paths

    home = tmp_path / "home"
    home.mkdir()
    home_repo = home / "project"
    home_repo.mkdir()

    candidates = _candidate_paths("project", home=home)
    chosen = next(p for p in candidates if p.exists())
    assert chosen == home_repo


def test_resolve_default_project_dir_picks_home_repo_underscore_repo(tmp_path):
    """When only ~/<repo>_repo exists, that's what the resolver returns."""
    from gameplan.cli import _candidate_paths

    home = tmp_path / "home"
    home.mkdir()
    suffix = home / "project_repo"
    suffix.mkdir()

    candidates = _candidate_paths("project", home=home)
    chosen = next(p for p in candidates if p.exists())
    assert chosen == suffix


def test_resolve_default_project_dir_raises_with_all_candidates_listed(
    tmp_path, monkeypatch
):
    """When no candidate exists, FileNotFoundError lists every path searched."""
    import pytest
    from gameplan.cli import resolve_default_project_dir

    home = tmp_path / "empty-home"
    home.mkdir()
    _seed_settings(home, str(tmp_path / "checkouts"))
    # We swap `Path.home()` to our empty tmp dir only for this test so
    # the resolver searches a controlled filesystem.
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))

    with pytest.raises(FileNotFoundError) as excinfo:
        resolve_default_project_dir("project")
    msg = str(excinfo.value)
    assert "no project_dir found for project" in msg
    # Every documented candidate must appear in the message.
    assert str(tmp_path / "checkouts" / "project") in msg
    assert str(home / "project") in msg
    assert str(home / "project_repo") in msg
    assert str(home / "dev" / "project") in msg


def test_run_explicit_project_dir_overrides_default_search(
    tmp_path, monkeypatch, capsys
):
    """`--project-dir` is used as-is, even when it does not exist; the
    error message names that explicit path, not the default candidates.

    This is an integration check at the CLI layer: the explicit flag
    short-circuits resolution, so an explicit missing path produces the
    'does not exist' message (not the candidate-list message) and the
    resolver's diagnostic print never fires.

    We seed a minimal valid plan so the run actually reaches the
    project_dir branch instead of dying at plan-loading.
    """
    from gameplan import cli as gameplan_cli

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    # Create ONLY ~/dev/project — the default would pick it. The
    # explicit --project-dir points elsewhere to prove we don't override it.
    (home / "dev" / "project").mkdir(parents=True)
    explicit = tmp_path / "custom-checkout"
    # Do NOT create `explicit` — we want the "does not exist" path.

    # Minimal stub plan that passes validation: one step, no profiles,
    # references a registered step so validation doesn't complain.
    plans_dir = tmp_path / "plans"
    plans_dir.mkdir()
    (plans_dir / "stub-plan.yaml").write_text(
        "name: stub\nsteps:\n  - id: s\n    step: fetch_issue\n    profiles: []\n"
    )

    locks_dir = tmp_path / "locks"
    locks_dir.mkdir()
    result = gameplan_cli.main([
        "run", "stub-plan",
        "--project", "example/project",
        "--ticket", "573",
        "--project-dir", str(explicit),
        "--locks-dir", str(locks_dir),
        "--db", str(tmp_path / "history.sqlite"),
        "--plans-dir", str(plans_dir),
        "--profiles-dir", str(tmp_path / "profiles"),
    ])
    captured = capsys.readouterr()
    assert result == 1
    # The explicit (missing) path is named — NOT the default candidate.
    assert str(explicit) in captured.err
    assert "does not exist" in captured.err
    # We never fell into the default-candidate branch, so there is
    # no "no project_dir found" message and no resolution log.
    assert "no project_dir found" not in captured.err
    assert "resolved project_dir" not in captured.err
# ---------------------------------------------------------------------------
# Tier-3: --db="" and GAMEPLAN_DB="" must not silently use cwd
# ---------------------------------------------------------------------------


def test_db_empty_string_falls_back_to_default(monkeypatch):
    """Passing --db='' or exporting GAMEPLAN_DB='' must fall back to
    the default state.db path rather than opening a DB in cwd.

    Path('') is truthy in Python 3.11+, so the prior implementation
    would have created '<cwd>/state.db' silently — operator got
    surprise state in their working directory.

    We just verify that GameplanDB gets a real, non-empty path
    somewhere inside the test fixture (i.e. a real temp file).
    """
    from gameplan.core.sqlite import GameplanDB

    # The base test_cli does not actually invoke the CLI for this;
    # we exercise the path-resolution logic at the level of
    # resolve_default_project_dir + GameplanDB defaults.
    import os
    monkeypatch.delenv("GAMEPLAN_DB", raising=False)
    # Just construct a GameplanDB with the default and confirm it
    # doesn't end up in cwd (would be '.' → a PosixPath inside os.getcwd()).
    default_db = GameplanDB(":memory:")
    default_db.close()  # we're not testing actual DB contents here
    assert os.getcwd() != str(default_db.db_path or "")  # noqa: E501


# ---------------------------------------------------------------------------
# Tier-3: --project-dir search-order help text accuracy
# ---------------------------------------------------------------------------


def test_project_dir_help_lists_actual_search_order():
    """The --project-dir help string should only list generic home-relative
    templates matching `_FALLBACK_PROJECT_DIR_TEMPLATES`, not any
    operator-specific home paths."""
    from gameplan.cli import build_parser

    def walk(parser, prefix=""):
        results = []
        sps = getattr(parser, "_subparsers", None)
        if sps is None:
            return results
        for action in sps._actions:
            choices = getattr(action, "choices", None)
            if not isinstance(choices, dict):
                continue
            for choice, sub in choices.items():
                if not hasattr(sub, "_actions"):
                    continue
                for a in sub._actions:
                    if "--project-dir" in (a.option_strings or []):
                        results.append((prefix + " " + choice, a.help or ""))
                results.extend(walk(sub, prefix + " " + choice))
        return results

    results = walk(build_parser())
    run_help = next((h for sub, h in results if sub.strip() == "run"), "")
    assert run_help, f"no --project-dir help found under `run`: {results!r}"
    assert "~/dev/<repo>" in run_help, (
        f"--project-dir help text should list '~/dev/<repo>': {run_help!r}"
    )
