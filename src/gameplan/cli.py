"""CLI for gameplan — argparse entrypoint."""

from __future__ import annotations

import argparse
import logging

log = logging.getLogger(__name__)
import json
import os
import sys
import time
from pathlib import Path
from typing import Optional

from gameplan import __version__
from gameplan.load_secrets import load_once as _load_secrets  # noqa: E402


# Default project_dir search, in priority order. The FIRST candidate
# is `projects_root` from ~/.gameplan/gui-settings.yaml — the same
# file the v2 Settings page writes, so the CLI and the GUI share one
# source of truth for "where do checkouts live". After that, generic
# home-dir conventions are searched, and the first existing directory wins.
_FALLBACK_PROJECT_DIR_TEMPLATES = (
    "~/{repo}",
    "~/{repo}_repo",
    "~/dev/{repo}",
)


def _projects_root(home: Path) -> Optional[str]:
    """projects_root from <home>/.gameplan/gui-settings.yaml, or None."""
    settings = home / ".gameplan" / "gui-settings.yaml"
    if not settings.is_file():
        return None
    import yaml

    try:
        data = yaml.safe_load(settings.read_text()) or {}
    except yaml.YAMLError:
        return None
    root = data.get("projects_root")
    return str(root) if root else None


def _candidate_paths(repo_name: str, home: Path | None = None) -> list[Path]:
    """Expand the default project_dir candidates against `home`
    (default: the current user's home). Exposed for tests that need
    to inject a tmp dir in place of the real `$HOME`."""
    base = home if home is not None else Path.home()
    candidates: list[Path] = []
    root = _projects_root(base)
    if root:
        candidates.append(Path(root).expanduser() / repo_name)
    candidates += [
        base / t.removeprefix("~/").format(repo=repo_name)
        for t in _FALLBACK_PROJECT_DIR_TEMPLATES
    ]
    return candidates


def default_project_dir_for(repo_name: str) -> list[Path]:
    """Return the candidate project_dir paths for `repo_name`, in priority order.

    Each candidate is `~`-expanded but never resolved against the
    filesystem — callers test `.exists()` to pick the first hit. The
    full list is also returned so the CLI can surface it when none of
    the candidates exist.
    """
    return _candidate_paths(repo_name)


def resolve_default_project_dir(repo_name: str) -> Path:
    """Pick the first existing default project_dir for `repo_name`.

    Raises FileNotFoundError with a message listing every candidate
    when none of the default search roots exist on disk.
    """
    candidates = default_project_dir_for(repo_name)
    for candidate in candidates:
        if candidate.exists():
            return candidate
    searched = "\n".join(f"  - {p}" for p in candidates)
    raise FileNotFoundError(
        f"no project_dir found for {repo_name}. Pass --project-dir <path> "
        f"or clone the repo into one of:\n{searched}"
    )


# Configure logging so the pilot shows what each step returns.
logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s %(name)s: %(message)s",
    stream=sys.stderr,
)


# Auto-load secrets at import time so subcommand handlers see them.
_load_secrets()


# --- Subcommand handlers ---

def _cmd_run_dry_run(args: argparse.Namespace) -> int:
    """Render every step's prompts and per-step budgets without invoking hermes.

    Issue #101. Skips lock, DB, worktree, hermes. Output: text by default;
    JSON if --json is also passed. Exit 0 unless plan/profile loading failed.
    """
    import json as _json
    from gameplan import steps as _steps  # noqa: F401  -- registers all steps
    from gameplan.dry_run import dry_run_plan, format_dry_run_text
    from gameplan.plan_loader import PlanLoader, PlanNotFound
    from gameplan.profile_loader import ProfileLoader
    from gameplan.step import all_step_names

    try:
        loader = PlanLoader(args.plans_dir)
        plan = loader.load(args.plan)
    except PlanNotFound as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    profile_loader = ProfileLoader(args.profiles_dir)
    try:
        registered_profiles = set(profile_loader.list_names())
    except Exception as e:
        print(f"profile load failed: {e}", file=sys.stderr)
        return 1
    registered_steps = set(all_step_names())
    plan_errors = plan.validate(registered_steps, registered_profiles)

    project_dir = args.project_dir
    project_dir_missing = False
    if project_dir is None:
        repo_name = args.project.split("/", 1)[-1]
        try:
            project_dir = resolve_default_project_dir(repo_name)
        except FileNotFoundError:
            project_dir = None
            project_dir_missing = True
    elif not project_dir.exists():
        project_dir_missing = True

    result = dry_run_plan(
        plan=plan,
        project=args.project,
        ticket_id=args.ticket,
        profile_loader=profile_loader,
        project_dir=project_dir,
    )

    if plan_errors:
        for err in plan_errors:
            result.errors.append(f"plan validate: {err}")
    if project_dir_missing:
        result.errors.append(
            f"project_dir not found for {args.project!r}; "
            f"rendering prompts with placeholder values. "
            f"Pass --project-dir or clone the repo before a real run."
        )

    if getattr(args, "json", False):
        print(_json.dumps(result.to_dict(), indent=2))
    else:
        print(format_dry_run_text(result))

    return 0


def cmd_run_batch(args: argparse.Namespace) -> int:
    """Sequentially dispatch a list of tickets through a plan (#105).

    CLI mirror of the Tauri GUI's batch.rs. Walks the ticket list
    sequentially (default --max-parallel 1) and prints one
    `[batch] ticket #N ...` line per ticket transition.
    """
    import json as _json
    from gameplan.run_batch import (
        format_batch_summary,
        parse_ticket_list,
        run_batch,
    )
    from gameplan.core.sqlite import GameplanDB, DEFAULT_DB_PATH as _DEFAULT_DB_PATH

    db_path = args.db or os.environ.get("GAMEPLAN_DB", "") or str(_DEFAULT_DB_PATH)

    # #116: validate `--tickets` BEFORE touching the filesystem. Pure
    # parsing is cheaper than resolving project_dir; a typo in --tickets
    # should be caught even when project_dir is also missing. The prior
    # order silently dropped the parse error if project_dir failed first.
    try:
        tickets = parse_ticket_list(args.tickets)
    except ValueError as e:
        print(f"error: --tickets: {e}", file=__import__("sys").stderr)
        return 2

    db = GameplanDB(db_path)
    try:
        project_dir = args.project_dir
        if project_dir is None:
            repo_name = args.project.split("/", 1)[-1]
            try:
                project_dir = resolve_default_project_dir(repo_name)
            except FileNotFoundError as e:
                print(f"error: {e}", file=__import__("sys").stderr)
                return 1
            print(f"resolved project_dir -> {project_dir} (from default candidates)",
                  file=__import__("sys").stderr)
        if not project_dir.exists():
            print(f"error: project_dir {project_dir} does not exist.",
                  file=__import__("sys").stderr)
            return 1

        worktrees_dir = Path(
            os.environ.get("GAMEPLAN_WORKTREES",
                           str(Path.home() / ".gameplan" / "worktrees"))
        )

        result = run_batch(
            plan_name=args.plan,
            project=args.project,
            tickets=tickets,
            plans_dir=args.plans_dir,
            profiles_dir=args.profiles_dir,
            project_dir=project_dir,
            worktrees_dir=worktrees_dir,
            db=db,
            on_lock=getattr(args, "on_lock", "fail"),
            allow_budget_overrun=getattr(args, "allow_budget_overrun", False),
            keep_worktree=getattr(args, "keep_worktree", False),
            stop_on_failure=getattr(args, "stop_on_failure", False),
            phase_gate=getattr(args, "phase_gate", False),
            continue_from_run_id=getattr(args, "continue_from", None),
        )
        if getattr(args, "json", False):
            print(_json.dumps(result.to_dict(), indent=2, default=str))
        else:
            print(format_batch_summary(result))
        return 0 if (result.failed == 0 and result.needs_human == 0 and result.error == 0) else 1
    finally:
        db.close()


def cmd_quickstart(args: argparse.Namespace) -> int:
    """Scaffold a starter workflow + profile + dirs in one command (#117).

    Designed for new users who have no plans, no profiles, and no idea
    where to start. Idempotent: re-running without --force does nothing
    if everything is already in place.

    Prints a 3-line next-steps hint at the end pointing at the editor
    commands and the dry-run command.
    """
    from gameplan.quickstart import (
        next_steps_hint,
        run_quickstart,
    )
    force = bool(getattr(args, "force", False))
    try:
        created_dirs, written_plans, written_profiles = run_quickstart(force=force)
    except Exception as e:
        print(f"error: quickstart failed: {e}", file=sys.stderr)
        return 1

    if created_dirs:
        print(f"created directories: {', '.join(str(d) for d in created_dirs)}")
    if written_plans:
        print(f"created plan: {written_plans[0]}")
    else:
        print("(plan starter-workflow already exists; pass --force to overwrite)")
    if written_profiles:
        print(f"created profile: {written_profiles[0]}")
    else:
        print("(profile starter-profile already exists; pass --force to overwrite)")

    print()
    print("Next steps:")
    print(next_steps_hint())
    return 0


def _default_detach_status_dir() -> "Path":
    """Where --detach daemon status files land by default.

    Lives under ~/.local/share/gameplan/detached/ — separate from
    the operator's plans/profiles/db so a status-file scan is
    cheap and a cleanup pass can target only detached state.
    """
    return Path("~/.local/share/gameplan/detached").expanduser()


def _write_detach_status(
    status_path: "Path",
    *,
    run_id: str,
    status: str,
    started_at: str,
    ended_at: str = "",
    error: str = "",
    parent_pid: int | None = None,
    plan: str = "",
    project: str = "",
    ticket: int = 0,
) -> None:
    """Persist a detached-run status snapshot to disk atomically.

    Writes JSON via a temp file + os.replace so a crash mid-write
    doesn't leave a half-formed file. Called by both the daemon
    (at start + at end) and the dispatcher (to write a "starting"
    marker before spawning).

    `plan`, `project`, and `ticket` are filled in by the daemon
    after it loads args. The dispatcher's pre-write "starting"
    marker leaves them empty because it doesn't know which
    ticket the daemon will be assigned to yet (the daemon
    derives its run_id from the DB).
    """
    import os
    payload = {
        "run_id": run_id,
        "status": status,
        "started_at": started_at,
        "ended_at": ended_at,
        "error": error,
        "parent_pid": parent_pid,
        "plan": plan,
        "project": project,
        "ticket": ticket,
    }
    status_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = status_path.with_suffix(status_path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True))
    os.replace(tmp, status_path)


def _cmd_run_spawn_detached(args: argparse.Namespace) -> int:
    """Spawn a daemonized subprocess and return its run_id.

    The interactive shell sees the run_id (from the status file the
    daemon writes early in its lifecycle) and exits 0. The daemon
    continues running the plan to completion in the background.

    If the operator already supplied a --detach-status-file, we
    use it. Otherwise we generate one under the default detached-
    status dir; the daemon re-derives this path the same way so
    they always agree.
    """
    import subprocess
    import sys
    from datetime import datetime, timezone

    # Status-file path: operator-supplied OR derived from a
    # pre-allocated run_id so both sides agree without IPC.
    status_path: Path = getattr(args, "detach_status_file", None)
    if status_path is None:
        # Pre-allocate a run_id so we know the daemon's status path
        # BEFORE it starts. (The daemon runs --detach-daemon and
        # writes its actual run_id to this file shortly after.)
        status_dir = _default_detach_status_dir()
        run_id_seed = datetime.now(timezone.utc).strftime("detach-%Y%m%dT%H%M%S-%f")
        status_path = status_dir / f"{run_id_seed}.json"

    status_path.parent.mkdir(parents=True, exist_ok=True)
    # Pre-write a "starting" marker so the operator (or
    # do_dispatch_batch) can detect a missing daemon.
    _write_detach_status(
        status_path,
        run_id="",
        status="starting",
        started_at=datetime.now(timezone.utc).isoformat(),
        parent_pid=os.getpid(),
    )

    # Build the daemon argv. We pass --detach-daemon so the
    # child knows it's the daemon. We pass --detach-status-file
    # so the child uses the same status file we pre-wrote.
    cmd = [sys.executable, "-m", "gameplan.cli", "run", args.plan,
           "--project", args.project, "--ticket", str(args.ticket),
           "--detach-daemon",
           "--detach-status-file", str(status_path)]
    if getattr(args, "plans_dir", None):
        cmd += ["--plans-dir", str(args.plans_dir)]
    if getattr(args, "profiles_dir", None):
        cmd += ["--profiles-dir", str(args.profiles_dir)]
    if getattr(args, "project_dir", None):
        cmd += ["--project-dir", str(args.project_dir)]
    if getattr(args, "db", None):
        cmd += ["--db", args.db]
    if getattr(args, "locks_dir", None):
        cmd += ["--locks-dir", str(args.locks_dir)]
    if getattr(args, "max_cost", None) is not None:
        cmd += ["--max-cost", str(args.max_cost)]

    # Spawn detached. Detach process group + redirect stdin/stdout
    # to /dev/null so the daemon doesn't keep the parent's tty
    # alive. We DON'T use start_new_session=True because that
    # would orphan the daemon from the parent's process group
    # entirely; we want it killable via the lockfile cleanup.
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=False,
        )
    except OSError as e:
        print(f"error: failed to spawn daemon: {e}", file=sys.stderr)
        _write_detach_status(
            status_path,
            run_id="",
            status="infra-failure",
            started_at=datetime.now(timezone.utc).isoformat(),
            error=str(e),
        )
        return 1

    # Wait up to 10 seconds for the daemon to write its run_id.
    # After that, assume the daemon will catch up and just exit
    # with the status path so the operator knows where to look.
    deadline = datetime.now(timezone.utc).timestamp() + 10.0
    while datetime.now(timezone.utc).timestamp() < deadline:
        time.sleep(0.2)
        try:
            data = json.loads(status_path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            continue
        if data.get("run_id"):
            print(f"detached: run_id={data['run_id']}")
            print(f"  status file: {status_path}")
            print(f"  daemon pid: {proc.pid}")
            return 0
        if data.get("status") == "infra-failure":
            print(f"error: daemon failed before recording run_id: {data.get('error')}",
                  file=sys.stderr)
            print(f"  status file: {status_path}", file=sys.stderr)
            return 1

    # Daemon hasn't written run_id yet — print what we know and exit.
    print(f"detached: daemon started, status not yet recorded")
    print(f"  status file: {status_path}")
    print(f"  daemon pid: {proc.pid}")
    return 0


def _cmd_run_detached_daemon(args: argparse.Namespace) -> int:
    """Inner daemon: run the plan to completion, write status at end.

    cmd_run() prints (not returns) the run_id. We can't easily
    intercept it, so we look up the most-recent run in the DB
    after cmd_run returns. The DB is keyed by (project, ticket,
    plan, started_at) — for the dispatch-batch use case, the
    daemon's run is the only one for this ticket, so the
    "most recent" lookup is unambiguous.

    The status file is rewritten at end with the final status.
    """
    from datetime import datetime, timezone

    status_path: Path = args.detach_status_file
    started_at = datetime.now(timezone.utc).isoformat()
    final_status = "infra-failure"
    error_msg = ""
    exit_code = 1
    try:
        # Strip --detach-daemon so cmd_run doesn't recurse.
        import copy
        inner_args = copy.copy(args)
        inner_args.detach_daemon = False
        inner_args.detach = False
        exit_code = cmd_run(inner_args)
        # Default status from exit code (legacy). Will be replaced
        # with the actual runner outcome if the DB row is available.
        # Read the actual final status from the DB. The runner
        # writes "needs_human" (do_halt), "budget_exceeded",
        # "failed", etc. — collapsing everything to "failed"
        # via exit code would lose information for do_dispatch_batch
        # which wants to treat intentional halts differently
        # from real failures. See fix/issue-178.
        final_status = "completed" if exit_code == 0 else "failed"
        try:
            from gameplan.core.sqlite import GameplanDB as _GDB, DEFAULT_DB_PATH as _DEFAULT_DB_PATH
            _db_path = args.db or os.environ.get("GAMEPLAN_DB", "") or str(_DEFAULT_DB_PATH)
            _db = _GDB(db_path=_db_path)
            _rec = _db.get_run_by_project_ticket(
                args.project, int(getattr(args, "ticket", 0) or 0),
            )
            if _rec is not None and _rec.status:
                final_status = _rec.status
        except Exception:
            pass
    except BaseException as e:
        final_status = "infra-failure"
        error_msg = f"{type(e).__name__}: {e}"
        log.exception("detached daemon crashed")
    finally:
        # Recover BOTH the run_id AND the actual final status
        # from the DB row cmd_run just wrote. The query is keyed
        # on (project, ticket), so it is unambiguous even when
        # multiple detached children for the same project land in
        # the same second (which the legacy before/after diff
        # could not handle). See #177.
        recovered_run_id = ""
        try:
            from gameplan.core.sqlite import (
                GameplanDB as _GDB,
                DEFAULT_DB_PATH as _DEFAULT_DB_PATH,
            )
            _db_path = (
                args.db
                or os.environ.get("GAMEPLAN_DB", "")
                or str(_DEFAULT_DB_PATH)
            )
            _db = _GDB(db_path=_db_path)
            _rec = _db.get_run_by_project_ticket(
                args.project,
                int(getattr(args, "ticket", 0) or 0),
            )
            if _rec is not None:
                if _rec.status:
                    final_status = _rec.status
                if _rec.run_id:
                    recovered_run_id = _rec.run_id
        except Exception:
            log.exception("daemon could not recover run_id from DB")
        _write_detach_status(
            status_path,
            run_id=recovered_run_id,
            status=final_status,
            started_at=started_at,
            ended_at=datetime.now(timezone.utc).isoformat(),
            error=error_msg,
            parent_pid=os.getppid(),
            plan=getattr(args, "plan", ""),
            project=getattr(args, "project", ""),
            ticket=int(getattr(args, "ticket", 0) or 0),
        )
    return exit_code


def _list_recent_runs(project: str, ticket_id: int, db_path: str | None) -> list[str]:
    """Return run_ids (newest-first) for the (project, ticket) pair.

    Used by the daemon to identify the run cmd_run just inserted
    by diffing against a pre-run snapshot.
    """
    try:
        if db_path is None:
            from gameplan.core.sqlite import DEFAULT_DB_PATH
            db_path = str(DEFAULT_DB_PATH)
        from gameplan.core.sqlite import GameplanDB
        db = GameplanDB(db_path=db_path)
        rows = db.list_runs(project=project, limit=20)
        return [r.run_id for r in rows if r.ticket_id == ticket_id]
    except Exception:
        return []


def cmd_run(args: argparse.Namespace) -> int:
    """Execute a gameplan end-to-end. Requires registered step modules."""
    # #101: --dry-run short-circuits the entire runner. We still load the
    # plan + profiles + check the step registry (cheap, surfaces the same
    # errors the operator would see on a real run), but we skip lock,
    # DB, worktree, and hermes entirely. The operator gets a per-step
    # preview of prompts + budgets + errors, in text or JSON.
    if getattr(args, "dry_run", False):
        return _cmd_run_dry_run(args)

    # #171: --detach spawns a daemon subprocess that runs the plan
    # to completion and writes its run_id + final status to a JSON
    # file. The interactive shell sees the run_id immediately.
    # --detach-daemon is the internal flag the daemon uses to
    # distinguish itself from the interactive caller.
    if getattr(args, "detach", False):
        return _cmd_run_spawn_detached(args)
    if getattr(args, "detach_daemon", False):
        return _cmd_run_detached_daemon(args)

    from datetime import datetime, timezone
    from gameplan import steps as _steps  # noqa: F401  -- registers all steps
    from gameplan.core.lockfile import (
        DEFAULT_LOCKS_DIR as _DEFAULT_LOCKS_DIR,
        Lockfile,
        LockfileHeld,
    )
    from gameplan.core.sqlite import GameplanDB
    from gameplan.plan_loader import PlanLoader, PlanNotFound
    from gameplan.profile_loader import ProfileLoader
    from gameplan.runner import Runner
    from gameplan.step import all_step_names

    # ---- lock policy ----
    # Honor --on-lock {fail,wait,steal} before doing any expensive setup
    # (plan load, profile load, runner construction). The lock's run_id
    # is metadata-only — the Runner generates its own run_id for the
    # SQLite record. This keeps the lock acquisition decoupled from
    # the runner's internal lifecycle.
    locks_dir = Path(getattr(args, "locks_dir", None) or _DEFAULT_LOCKS_DIR).expanduser()
    lock = Lockfile(project=args.project, ticket_id=args.ticket, locks_dir=locks_dir)
    lock_run_id = datetime.now(timezone.utc).strftime("cli-%Y%m%dT%H%M%S")
    try:
        if args.on_lock == "fail":
            lock.acquire(run_id=lock_run_id, on_lock="fail")
        elif args.on_lock == "wait":
            lock.acquire(
                run_id=lock_run_id, on_lock="wait",
                poll_interval=args.lock_poll_interval,
                max_wait=args.lock_wait_deadline,
            )
        elif args.on_lock == "steal":
            lock.steal(run_id=lock_run_id)
        else:
            print(f"error: invalid --on-lock value {args.on_lock!r}", file=sys.stderr)
            return 2
    except LockfileHeld as e:
        print(f"error: {e}", file=sys.stderr)
        return EX_TEMPFAIL
    except TimeoutError as e:
        # on_lock=wait timed out
        print(f"error: {e}", file=sys.stderr)
        return EX_TEMPFAIL

    # ---- plan + profile validation ----
    try:
        loader = PlanLoader(args.plans_dir)
        plan = loader.load(args.plan)
    except PlanNotFound as e:
        lock.release()
        print(f"error: {e}", file=sys.stderr)
        # #133: tell the operator how to bootstrap a plan instead of
        # just printing "not found."
        print("", file=sys.stderr)
        print("Next:", file=sys.stderr)
        print(f"  gameplan quickstart                # scaffold a starter plan + profile",
              file=sys.stderr)
        print(f"  gameplan plan new {args.plan}        # or scaffold this specific plan",
              file=sys.stderr)
        print(f"  gameplan plan list                 # see what's already there",
              file=sys.stderr)
        return 1

    # Validate
    profile_loader = ProfileLoader(args.profiles_dir)
    try:
        registered_profiles = set(profile_loader.list_names())
    except Exception as e:
        lock.release()
        print(f"profile load failed: {e}", file=sys.stderr)
        return 1
    registered_steps = set(all_step_names())
    errors = plan.validate(registered_steps, registered_profiles)
    if errors:
        lock.release()
        print(f"plan validation failed ({len(errors)} error(s)):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    db_path = args.db or os.environ.get("GAMEPLAN_DB", "")
    if not db_path:
        from gameplan.core.sqlite import DEFAULT_DB_PATH
        db_path = str(DEFAULT_DB_PATH)
    db = GameplanDB(db_path)
    worktrees_dir = Path(os.environ.get("GAMEPLAN_WORKTREES", str(Path.home() / ".gameplan" / "worktrees")))

    # #111: --only-step truncates the plan at the named step. We do this
    # BEFORE constructing the Runner so the runner walks a smaller DAG.
    # The CLI's lock + worktree + DB lifecycle is unchanged; we just feed
    # the runner a shorter plan.
    only_step_id = getattr(args, "only_step", None)
    if only_step_id:
        from gameplan.only_step import (
            OnlyStepDeferredUnsupported,
            OnlyStepEdgesUnsupported,
            OnlyStepNotFound,
            format_only_step_banner,
            truncate_plan_to_step,
        )
        original_step_count = len(plan.steps)
        try:
            plan = truncate_plan_to_step(plan, only_step_id)
        except OnlyStepNotFound as e:
            lock.release()
            print(f"error: {e}", file=sys.stderr)
            return 2
        except OnlyStepDeferredUnsupported as e:
            lock.release()
            print(f"error: {e}", file=sys.stderr)
            return 2
        except OnlyStepEdgesUnsupported as e:
            lock.release()
            print(f"error: {e}", file=sys.stderr)
            return 2
        print(format_only_step_banner(plan, only_step_id, original_step_count),
              file=sys.stderr)

    # #148: --continue-from <run-id> drops already-succeeded steps
    # from the front of the plan and seeds the runner's
    # `last_result_data` from the persisted step_results so the
    # resumed run picks up where the failed run left off. Composes
    # with --only-step (resume first, then truncate).
    continue_from_run_id = getattr(args, "continue_from", None)
    if continue_from_run_id:
        from gameplan.resume_plan import (
            format_resume_banner,
            seed_state_from_run,
            truncate_plan_after_first_failure,
            _step_outcomes_by_id,
        )
        source = db.get_run(continue_from_run_id)
        if source is None:
            lock.release()
            print(
                f"error: --continue-from: no run with id "
                f"{continue_from_run_id!r}",
                file=sys.stderr,
            )
            return 1
        if source.status == "completed":
            lock.release()
            print(
                f"error: --continue-from: run {continue_from_run_id!r} "
                f"already completed (nothing to resume)",
                file=sys.stderr,
            )
            return 1
        outcomes = _step_outcomes_by_id(db, continue_from_run_id)
        original_step_count = len(plan.steps)
        new_plan, from_step_id = truncate_plan_after_first_failure(
            plan, outcomes,
        )
        if from_step_id is None:
            lock.release()
            print(
                f"error: --continue-from: run {continue_from_run_id!r} "
                f"has no failed steps to resume from",
                file=sys.stderr,
            )
            return 1
        plan = new_plan
        skipped = original_step_count - len(plan.steps)
        args._resume_seed = seed_state_from_run(db, continue_from_run_id)
        print(
            format_resume_banner(
                plan.name, continue_from_run_id, from_step_id, skipped,
            ),
            file=sys.stderr,
        )

    runner = Runner(profile_loader=profile_loader, db=db, worktrees_dir=worktrees_dir)
    # #93: --allow-budget-overrun is an escape hatch for operators
    # who have explicitly accepted going past a profile's budget_usd
    # (e.g. a debugging session where the cap is intentionally low).
    runner.allow_budget_overrun = bool(getattr(args, "allow_budget_overrun", False))
    # project_dir: explicit flag wins; otherwise search the operator's
    # standard checkout roots (mirrors the v2 GUI resolver). The first
    # directory that exists on disk wins; if none exist, the error
    # message lists the candidates so the operator knows where to look.
    project_dir = args.project_dir
    if project_dir is None:
        repo_name = args.project.split("/", 1)[-1]
        try:
            project_dir = resolve_default_project_dir(repo_name)
        except FileNotFoundError as e:
            lock.release()
            print(f"error: {e}", file=sys.stderr)
            return 1
        print(f"resolved project_dir -> {project_dir} (from default candidates)", file=sys.stderr)
    if not project_dir.exists():
        lock.release()
        print(f"error: project_dir {project_dir} does not exist. "
              f"Pass --project-dir <path> or `git clone` the repo first.", file=sys.stderr)
        return 1
    try:
        run_id = runner.run(
            plan, project=args.project, ticket_id=args.ticket,
            project_dir=project_dir,
            keep_worktree=getattr(args, "keep_worktree", False),
            # #147: hard cap. None means "no cap" (existing behavior).
            max_cost_usd=getattr(args, "max_cost", None),
            # #148: optional carry-forward seed from --continue-from.
            resume_seed=getattr(args, "_resume_seed", None),
            # The CLI layer acquired the lock above (--on-lock flag);
            # the runner must not acquire/release it again or it
            # waits on its own process's lock until max_wait (run
            # 84ccf1d3 self-deadlocked 30 minutes on this).
            skip_lock=True,
        )
    except Exception as e:
        lock.release()
        print(f"run failed: {e}", file=sys.stderr)
        # #133: surface the next step. We don't have a run_id here
        # (the runner raised before recording one), so the hint is
        # the cheaper "check the failed run via runs list" path.
        print("", file=sys.stderr)
        print("Next:", file=sys.stderr)
        print("  gameplan runs list --failure-only    # find the failing run-id",
              file=sys.stderr)
        print("  gameplan runs show <run-id>           # full trajectory + raw_output",
              file=sys.stderr)
        return 1

    # Successful exit — release the lock so the next run can proceed.
    lock.release()

    record = db.get_run(run_id)
    if record:
        print(f"run_id={run_id} status={record.status} cost=${record.cost_usd:.4f}")
        # #133: when the run failed or needs human attention, surface
        # the next step the operator can take. The hint is generated
        # from the run record (no string-matching on the error itself),
        # so it stays correct across the step set.
        if record.status in ("failed", "needs_human"):
            print("", file=sys.stderr)
            print("Next:", file=sys.stderr)
            print(f"  gameplan runs show {run_id}     # full trajectory + raw_output of the failing step",
                  file=sys.stderr)
            print(f"  gameplan run {plan} --project {args.project} --ticket {args.ticket} "
                  f"--only-step <step_id>     # replay the failing step (read it from `runs show` first)",
                  file=sys.stderr)
        # #147: budget_exceeded is its own next-step — operator needs
        # to either raise the cap or accept the partial run. Re-run
        # without --max-cost if they want to push through.
        if record.status == "budget_exceeded":
            print("", file=sys.stderr)
            print(f"Run halted: cost ${record.cost_usd:.4f} crossed --max-cost.",
                  file=sys.stderr)
            print("Next:", file=sys.stderr)
            print(f"  gameplan runs show {run_id}     # see which step consumed the cap",
                  file=sys.stderr)
            print(f"  gameplan run {plan} --project {args.project} --ticket {args.ticket} "
                  f"--max-cost <higher>     # resume with a larger cap",
                  file=sys.stderr)
            print(f"  gameplan run {plan} --project {args.project} --ticket {args.ticket} "
                  f"# resume without --max-cost if you've accepted the cost",
                  file=sys.stderr)
        return 0 if record.status == "completed" else 1
    return 0


def cmd_profile_list(args: argparse.Namespace) -> int:
    """List configured profile names."""
    from gameplan.profile_loader import ProfileLoader
    loader = ProfileLoader(args.profiles_dir)
    names = loader.list_names()
    if not names:
        print("(no profiles configured)")
    for name in names:
        print(name)
    return 0


def cmd_profile_show(args: argparse.Namespace) -> int:
    """Show details for one profile.

    Issue #114: the prior shape printed char counts for system_prompt and
    prompt_template; operators editing a profile wanted to *see* the
    rendered text. We now print the contents, truncated to 2000 chars per
    field (matching `dry-run`'s contract) with a marker when truncated.
    """
    from gameplan.profile_loader import ProfileLoader
    loader = ProfileLoader(args.profiles_dir)
    try:
        profile = loader.load(args.name)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"name: {profile.name}")
    print(f"model.provider: {profile.model_provider}")
    print(f"model.id: {profile.model_id}")
    print(f"model.base_url: {profile.model_base_url}")
    print(f"budget_usd: {profile.budget_usd if profile.budget_usd is not None else 'unset (no cap)'}")

    # Render the prompts. Truncate at 2000 chars (matching dry-run's contract)
    # with a marker showing how much was elided. The full text is still
    # available via `gameplan profile edit <name>`. (#114)
    def _render_field(label: str, text: str, limit: int = 2000) -> None:
        if not text:
            print(f"{label}: (empty)")
            return
        if len(text) <= limit:
            print(f"{label}:")
            for line in text.splitlines() or [""]:
                print(f"  {line}")
        else:
            shown = text[:limit]
            hidden = len(text) - limit
            print(f"{label}:")
            for line in shown.splitlines() or [""]:
                print(f"  {line}")
            print(f"  ... ({hidden} more chars — `gameplan profile edit {profile.name}` to see all)")

    _render_field("system_prompt", profile.system_prompt)
    _render_field("prompt_template", profile.prompt_template)
    return 0


def cmd_profile_new(args: argparse.Namespace) -> int:
    """Scaffold a new profile YAML at ~/.gameplan/profiles/<name>.yaml.

    Issue #102. Default mode renders a fresh starter using the operator's
    default model from ~/.hermes/config.yaml. With --from, copies an
    existing profile (renamed). Refuses to overwrite unless --force.

    After writing, prints the path and reminds the operator to validate
    the resulting file with `gameplan profile show <name>`.
    """
    from gameplan.scaffold import ScaffoldExistsError, write_profile_starter
    try:
        path = write_profile_starter(
            args.name,
            args.profiles_dir,
            provider=getattr(args, "provider", None),
            model_id=getattr(args, "model_id", None),
            from_existing=getattr(args, "from_existing", None),
            force=args.force,
        )
    except ScaffoldExistsError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"created {path}")
    print(f"edit it: $EDITOR {path}")
    print(f"verify:  gameplan profile show {args.name}")
    return 0


def cmd_profile_edit(args: argparse.Namespace) -> int:
    """Open a profile in $EDITOR.

    Issue #102. Convenience command so the operator doesn't have to
    remember the ~/.gameplan/profiles/ path. Refuses to edit a profile
    that doesn't exist (use `gameplan profile new` first).

    Editors: $VISUAL → $EDITOR → 'code' → 'cursor' → 'vim' → 'vi' → 'nano'
    (first one on PATH wins). The intent is to pick a GUI editor when
    possible because operators usually run this from a non-interactive
    shell where `vi` works but feels hostile.
    """
    from gameplan.profile_loader import ProfileLoader
    from gameplan.scaffold import find_editor
    profiles_dir = Path(args.profiles_dir).expanduser()
    target = profiles_dir / f"{args.name}.yaml"
    if not target.exists():
        print(f"error: profile {args.name!r} not found at {target}. "
              f"Run `gameplan profile new {args.name}` first.", file=sys.stderr)
        return 1
    editor = find_editor()
    if editor is None:
        print("error: no editor configured. Set $EDITOR (or $VISUAL), "
              "or install one of: code, cursor, vim, vi, nano.",
              file=sys.stderr)
        return 1
    import subprocess
    rc = subprocess.call([editor, str(target)])
    return rc





def cmd_import_agents(args: argparse.Namespace) -> int:
    """Borrow crewai-pipeline agents as gameplan profiles."""
    from pathlib import Path

    from gameplan.import_agents import import_agents
    from gameplan.profile_loader import ProfileLoader

    try:
        profiles = import_agents(
            Path(args.agents_yaml),
            args.project,
            include_roles=args.roles,
            shared=args.shared,
        )
    except (ValueError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    loader = ProfileLoader(args.profiles_dir)
    written, skipped = [], []
    for p in profiles:
        errors = p.validate()
        if errors:
            print(f"error: {p.name} invalid: {errors}", file=sys.stderr)
            return 1
        target = loader.profiles_dir / f"{p.name}.yaml"
        if target.exists() and not args.force:
            skipped.append(p.name)
            continue
        if not args.dry_run:
            loader.save(p)
        written.append(p.name)

    verb = "would write" if args.dry_run else "wrote"
    for name in written:
        print(f"{verb} {name}")
    for name in skipped:
        print(f"skipped {name} (exists — pass --force to overwrite)")
    return 0


def cmd_plan_list(args: argparse.Namespace) -> int:
    """List configured gameplans."""
    from gameplan.plan_loader import PlanLoader
    loader = PlanLoader(args.plans_dir)
    names = loader.list_names()
    if not names:
        print("(no plans configured)")
    for name in names:
        print(name)
    return 0


def cmd_plan_show(args: argparse.Namespace) -> int:
    """Show plan YAML."""
    from gameplan.plan_loader import PlanLoader
    loader = PlanLoader(args.plans_dir)
    try:
        plan = loader.load(args.name)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(plan.to_yaml())
    return 0


def cmd_plan_validate(args: argparse.Namespace) -> int:
    """Validate a plan against registered steps + profiles."""
    from gameplan.plan_loader import PlanLoader
    from gameplan.profile_loader import ProfileLoader
    from gameplan.step import all_step_names
    from gameplan import steps as _steps  # noqa: F401  -- registers all steps
    loader = PlanLoader(args.plans_dir)
    try:
        plan = loader.load(args.name)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    profile_loader = ProfileLoader(args.profiles_dir)
    errors = plan.validate(
        registered_steps=set(all_step_names()),
        registered_profiles=set(profile_loader.list_names()),
    )
    if errors:
        print(f"FAILED ({len(errors)} error(s)):")
        for err in errors:
            print(f"  - {err}")
        return 1
    print(f"OK: plan {plan.name!r} validates")
    return 0


def cmd_plan_examples(args: argparse.Namespace) -> int:
    """List or install the example pipelines shipped with the wheel.

    Without --copy-to: just list what's available. With --copy-to <dir>:
    copy every example YAML (and the README) into that directory.
    Existing files are NOT overwritten unless --force.
    """
    from gameplan.examples_loader import examples_dir, list_example_names
    try:
        d = examples_dir()
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    names = list_example_names()
    print(f"Example pipelines ({len(names)}):")
    for name in names:
        # Read the first comment line as a one-line summary
        try:
            first_line = (d / f"{name}.yaml").read_text().splitlines()[0]
        except (OSError, IndexError):
            first_line = ""
        summary = first_line.lstrip("# ").strip() if first_line.startswith("#") else ""
        if summary:
            print(f"  {name:<24} {summary}")
        else:
            print(f"  {name}")
    print(f"\nSource: {d}")

    if args.copy_to:
        target = Path(args.copy_to).expanduser()
        target.mkdir(parents=True, exist_ok=True)
        copied = 0
        skipped = 0
        for name in names:
            src_path = d / f"{name}.yaml"
            dst_path = target / f"{name}.yaml"
            if dst_path.exists() and not args.force:
                skipped += 1
                continue
            dst_path.write_text(src_path.read_text())
            copied += 1
        # README too
        readme = d / "README.md"
        if readme.is_file():
            dst_readme = target / "README.md"
            if not dst_readme.exists() or args.force:
                dst_readme.write_text(readme.read_text())
        print(f"\nCopied {copied} file(s) to {target} ({skipped} skipped)")
    return 0


def cmd_plan_new(args: argparse.Namespace) -> int:
    """Scaffold a new plan YAML at ~/.gameplan/plans/<name>.yaml.

    Issue #102. Renders a 3-step starter (fetch_issue → do_attempt_fix →
    do_create_pr) and points the operator at `gameplan plan validate`
    to confirm it parses. Refuses to overwrite unless --force.

    The starter references a profile named `coder-profile`; the operator
    either creates one with `gameplan profile new coder-profile` or edits
    the YAML to point at an existing profile.
    """
    from gameplan.scaffold import ScaffoldExistsError, write_plan_starter
    try:
        path = write_plan_starter(
            args.name,
            args.plans_dir,
            force=args.force,
        )
    except ScaffoldExistsError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"created {path}")
    print(f"edit it: $EDITOR {path}")
    print(f"verify:  gameplan plan validate {args.name}")
    print(f"try it:  gameplan run {args.name} --project owner/repo --ticket N --dry-run")
    return 0


def cmd_plan_edit(args: argparse.Namespace) -> int:
    """Open a plan in $EDITOR.

    Issue #102. Convenience command so the operator doesn't have to
    remember the ~/.gameplan/plans/ path. Refuses to edit a plan that
    doesn't exist (use `gameplan plan new` first).

    See cmd_profile_edit for the editor resolution order.
    """
    from gameplan.scaffold import find_editor
    plans_dir = Path(args.plans_dir).expanduser()
    target = plans_dir / f"{args.name}.yaml"
    if not target.exists():
        print(f"error: plan {args.name!r} not found at {target}. "
              f"Run `gameplan plan new {args.name}` first.", file=sys.stderr)
        return 1
    editor = find_editor()
    if editor is None:
        print("error: no editor configured. Set $EDITOR (or $VISUAL), "
              "or install one of: code, cursor, vim, vi, nano.",
              file=sys.stderr)
        return 1
    import subprocess
    rc = subprocess.call([editor, str(target)])
    return rc





def cmd_step_list(args: argparse.Namespace) -> int:
    """List registered step types.

    The v2 GUI's editor palette calls this to populate its add-step
    menu (shelling out to the CLI keeps the GUI's step list in sync
    with the v1 registry — no duplicated hardcoded list).

    Issue #115: text mode now also prints a one-line description per
    step (first paragraph of the step's docstring), reusing the
    `step_info` primitive. JSON mode is unchanged: `{"steps": [...]}`.
    """
    from gameplan.step import all_step_names
    from gameplan import steps as _steps  # noqa: F401  -- registers all steps
    names = all_step_names()
    if getattr(args, "json", False):
        import json as _json
        print(_json.dumps({"steps": names}))
        return 0

    # Build (name, description) rows. If `step_info` raises (unknown
    # step — shouldn't happen since these came from the registry), fall
    # back to a placeholder description rather than crashing the list.
    from gameplan.step_info import step_info as _step_info
    rows: list[tuple[str, str]] = []
    for n in names:
        try:
            info = _step_info(n)
            # First line of description, stripped. Multi-line docstrings
            # get the first paragraph only.
            first_line = (info.description or "").splitlines()[0].strip() if info.description else ""
        except AttributeError:
            # Step class has no .description attribute — benign, fall
            # through to placeholder.
            first_line = "(no description)"
        rows.append((n, first_line))

    # Align the name column to the widest name.
    name_width = max(len("STEP NAME"), max(len(r[0]) for r in rows))
    print(f"{'STEP NAME'.ljust(name_width)}  DESCRIPTION")
    print(f"{'-' * name_width}  {'-' * 11}")
    for name, desc in rows:
        print(f"{name.ljust(name_width)}  {desc}")
    return 0


def cmd_step_info(args: argparse.Namespace) -> int:
    """Print a one-screen summary of one registered step (issue #103).

    The summary covers: class + module, source path, description
    (first paragraph of the docstring), expected OUTCOME values the
    model is asked to emit, parameters the step reads from state,
    return value, retry-policy hint.

    Use --json to get the same content as a single JSON document
    (the GUI's DAG node tooltip consumes this).
    """
    import json as _json
    from gameplan.step_info import format_step_info_text, step_info
    try:
        info = step_info(args.name)
    except KeyError as e:
        print(f"error: no step registered as {args.name!r}; "
              f"run `gameplan step list` for the available steps.",
              file=__import__("sys").stderr)
        return 1
    if getattr(args, "json", False):
        print(_json.dumps(info.to_dict(), indent=2))
    else:
        print(format_step_info_text(info))
    return 0


def cmd_runs_show(args: argparse.Namespace) -> int:
    """Print one run's trajectory + cost + failure context (#104).

    `gameplan runs show <run-id>` is the CLI mirror of the Tauri GUI's
    RunDetail.tsx. Surfaces the same data the GUI dashboard shows, in
    greppable text. With --json, emits a single JSON document for the
    GUI or scripts. With --failure-only on `runs list`, filters to
    runs whose status is failed/needs_human (the operator's "what
    went wrong last" command).
    """
    import json as _json
    from gameplan.core.sqlite import GameplanDB, DEFAULT_DB_PATH
    from gameplan.runs_show import (
        build_run_show,
        format_failing_step_raw_output,
        format_run_show_text,
    )
    # Honor --db (matches cmd_cost) then GAMEPLAN_DB env, then default.
    db_path = getattr(args, "db", None) or os.environ.get("GAMEPLAN_DB", "") or str(DEFAULT_DB_PATH)
    db = GameplanDB(db_path)
    try:
        result = build_run_show(db, args.run_id)
    finally:
        db.close()
    if result is None:
        print(f"error: no run with id {args.run_id!r}", file=__import__("sys").stderr)
        return 1
    if getattr(args, "json", False):
        print(_json.dumps(result.to_dict(), indent=2, default=str))
    else:
        text = format_run_show_text(result)
        # If the run failed, surface the failing step's raw_output too
        # so the operator sees WHY without opening the worktree.
        # We reopen the DB because the first one was closed above.
        if result.failing_step_id:
            from gameplan.core.sqlite import GameplanDB as _GDB
            db2 = _GDB(db_path)
            try:
                raw_section = format_failing_step_raw_output(db2, result)
            finally:
                db2.close()
            if raw_section:
                text += "\n\n" + raw_section
        print(text)
    return 0


def cmd_runs_list(args: argparse.Namespace) -> int:
    """List recent runs.

    With --failure-only, filters to runs whose status is failed or
    needs_human — the operator's "what went wrong last" command (#104).
    Without --failure-only, shows every run (default).

    Output is an aligned text table with column headers (issue #113):
    the prior tab-separated form was unreadable when scanning >3 rows.
    """
    from datetime import datetime
    from gameplan.core.sqlite import GameplanDB, DEFAULT_DB_PATH
    db_path = getattr(args, "db", None) or os.environ.get("GAMEPLAN_DB", "") or str(DEFAULT_DB_PATH)
    db = GameplanDB(db_path)
    try:
        runs = db.list_runs(limit=args.limit)
        if getattr(args, "failure_only", False):
            runs = [r for r in runs if r.status in ("failed", "needs_human")]
        if not runs:
            if getattr(args, "failure_only", False):
                print("(no failed or needs_human runs)")
            else:
                print("(no runs recorded)")
            return 0

        # Format the `started` column as local-time YYYY-MM-DD HH:MM:SS so
        # the column widths stay bounded. SQLite stores UTC ISO timestamps;
        # we render them compactly here. (#113)
        def _fmt_started(iso: str) -> str:
            try:
                dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
                return dt.strftime("%Y-%m-%d %H:%M:%S")
            except (ValueError, AttributeError):
                return iso or "-"

        rows = [
            (
                r.run_id,
                f"{r.project}#{r.ticket_id}",
                r.status,
                f"${r.cost_usd:.4f}",
                _fmt_started(r.started_at),
            )
            for r in runs
        ]
        headers = ("RUN ID", "TICKET", "STATUS", "COST", "STARTED")
        widths = [max(len(h), max(len(row[i]) for row in rows)) for i, h in enumerate(headers)]

        def _fmt_row(row):
            return "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row))

        print(_fmt_row(headers))
        print(_fmt_row(tuple("-" * w for w in widths)))
        for row in rows:
            print(_fmt_row(row))
    finally:
        db.close()
    return 0


def cmd_runs_prune(args: argparse.Namespace) -> int:
    """#155: prune old runs to bound DB size.

    Deletes runs older than `--older-than` (default 30d) EXCEPT:
      - `--keep-failure N`: always preserve the N most recent
        non-completed runs (most useful for debugging).

    `--dry-run` prints what would be deleted without touching the DB.
    `--vacuum` runs SQLite VACUUM afterward to reclaim disk space.

    Exit 0 on success, 1 on error. Reports the count of deleted runs
    + total bytes freed (estimate from run count × avg row size).
    """
    from datetime import datetime, timedelta, timezone

    from gameplan.core.sqlite import DEFAULT_DB_PATH, GameplanDB

    env_db = os.environ.get("GAMEPLAN_DB", "").strip()
    db_path = (
        Path(args.db) if getattr(args, "db", None) and args.db.strip()
        else Path(env_db) if env_db
        else DEFAULT_DB_PATH
    )

    db = GameplanDB(db_path)
    try:
        cutoff_str = (
            datetime.now(timezone.utc) - timedelta(days=args.older_than)
        ).isoformat()
        all_runs = db.list_runs(limit=10_000)
        candidates = [r for r in all_runs if r.started_at < cutoff_str]

        # If --keep-failure N, drop the N most-recent non-completed
        # runs from the deletion set.
        keep_n = getattr(args, "keep_failure", 0)
        if keep_n > 0:
            non_completed = sorted(
                [r for r in candidates if r.status != "completed"],
                key=lambda r: r.started_at,
                reverse=True,
            )
            keep_ids = {r.run_id for r in non_completed[:keep_n]}
            candidates = [r for r in candidates if r.run_id not in keep_ids]

        if args.dry_run:
            print(f"[dry-run] would delete {len(candidates)} run(s)")
            for r in candidates[:20]:
                status_marker = " (failed)" if r.status != "completed" else ""
                print(
                    f"  {r.run_id} {r.project}#{r.ticket_id} "
                    f"{r.started_at[:10]} {r.status}{status_marker}",
                    file=sys.stderr,
                )
            if len(candidates) > 20:
                print(f"  ... and {len(candidates) - 20} more", file=sys.stderr)
            return 0

        for r in candidates:
            db.delete_run(r.run_id)

        if candidates:
            print(f"deleted {len(candidates)} run(s) older than {args.older_than}d")
        else:
            print("nothing to prune")

        if getattr(args, "vacuum", False):
            db.vacuum()
            print("vacuumed")
    finally:
        db.close()
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    """Live-tail a running run.

    Issue #136. Polls the SQLite DB every `--interval` seconds (default 1s)
    and prints:
      - run_id, status, cost so far, elapsed time
      - per-step progress (steps done / total, current step name + outcome)

    Ctrl-C exits cleanly. `--once` takes a single snapshot and exits. Exit
    code is 0 once the run reaches a terminal status, or 1 if the run_id
    doesn't exist.
    """
    import os
    import signal
    import time as _time
    from datetime import datetime, timezone
    from gameplan.core.sqlite import GameplanDB, DEFAULT_DB_PATH

    db_path = args.db or os.environ.get("GAMEPLAN_DB", "") or str(DEFAULT_DB_PATH)
    interval = max(0.2, float(args.interval))

    # SIGINT handler that flips a flag instead of raising — keeps the
    # loop's exit path explicit and lets us print a goodbye line.
    stop = {"flag": False}

    def _on_sigint(_sig, _frame):
        stop["flag"] = True

    prev_handler = signal.signal(signal.SIGINT, _on_sigint)

    def _fmt_elapsed(started_at: str) -> str:
        try:
            t = datetime.fromisoformat(started_at)
            # SQLite-stored timestamps may or may not carry tz info.
            # Force UTC if naive so we can subtract from now() safely.
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
            delta = datetime.now(timezone.utc) - t
            s = int(delta.total_seconds())
            if s < 60:
                return f"{s}s"
            if s < 3600:
                return f"{s // 60}m{s % 60:02d}s"
            return f"{s // 3600}h{(s % 3600) // 60:02d}m{s % 60:02d}s"
        except (ValueError, AttributeError):
            return "-"

    try:
        db = GameplanDB(db_path)
        try:
            run = db.get_run(args.run_id)
            if run is None:
                print(f"error: no run with id {args.run_id!r}", file=__import__("sys").stderr)
                return 1

            terminal = {"completed", "failed", "needs_human", "cancelled"}

            while True:
                # Re-fetch the run row + step rows each tick.
                run = db.get_run(args.run_id)
                if run is None:
                    print(f"\nrun {args.run_id} disappeared from the DB", file=__import__("sys").stderr)
                    return 1

                step_rows = db.list_step_results(args.run_id)
                attempts_by_step: dict[str, int] = {}
                last_outcome_by_step: dict[str, str] = {}
                for r in step_rows:
                    sid = r.get("step_id", "?")
                    attempts_by_step[sid] = max(attempts_by_step.get(sid, 0), r.get("attempt", 0))
                    o = r.get("outcome")
                    if o:
                        last_outcome_by_step[sid] = o

                # Render a single line — \r clears it so the next tick
                # overwrites. Plain print on a final tick so the
                # operator can scroll back.
                line = (
                    f"[{_time.strftime('%H:%M:%S')}] "
                    f"run_id={run.run_id[:8]} status={run.status} "
                    f"cost=${run.cost_usd:.4f} elapsed={_fmt_elapsed(run.started_at)} "
                    f"steps={len(step_rows)} "
                )
                if attempts_by_step:
                    last_step = list(attempts_by_step.keys())[-1]
                    last_outcome = last_outcome_by_step.get(last_step, "running")
                    line += f"current={last_step}({last_outcome})"
                is_terminal = run.status in terminal
                if is_terminal or args.once:
                    print(line)
                    print(f"run reached terminal status: {run.status}")
                    return 0 if run.status == "completed" else 1
                print(line, end="\r", flush=True)

                if stop["flag"]:
                    print("\nstopped")
                    return 0

                _time.sleep(interval)
        finally:
            db.close()
    finally:
        signal.signal(signal.SIGINT, prev_handler)


def cmd_doctor(args: argparse.Namespace) -> int:
    """Issue #153: one-shot self-diagnostic.

    Walks the operator's environment and prints a green/yellow/red
    summary for each subsystem (secrets, DB, plans dir, profiles
    dir, locks, migrations, vendored openspec bin). Returns 0 if
    all green, 1 if any red.

    Yellow (warnings) don't fail the check — they're informational.

    Yellow/red lines include the exact next command the operator
    should run.
    """
    from pathlib import Path

    from gameplan import __version__
    from gameplan.core.lockfile import DEFAULT_LOCKS_DIR, Lockfile
    from gameplan.core.migrations import migration_diagnostics
    from gameplan.core.sqlite import DEFAULT_DB_PATH, GameplanDB
    from gameplan.plan_loader import DEFAULT_PLANS_DIR
    from gameplan.profile_loader import DEFAULT_PROFILES_DIR

    # Resolve paths the same way cmd_run does, env-first.
    db_path = (
        Path(args.db) if getattr(args, "db", None)
        else Path(os.environ.get("GAMEPLAN_DB", "") or DEFAULT_DB_PATH)
    )

    print(f"gameplan doctor v{__version__}")
    print("")

    any_red = False
    any_yellow = False

    def line(status: str, msg: str) -> None:
        nonlocal any_red, any_yellow
        print(f"  {status} {msg}")
        if status == "RED":
            any_red = True
        elif status == "YELLOW":
            any_yellow = True

    # --- gameplan install ---
    print("Installation")
    line("OK", f"gameplan v{__version__}")

    # --- secrets ---
    print("")
    print("Secrets")
    secrets_file = Path("~/.gameplan/.env.secrets").expanduser()
    symlink_target = secrets_file.is_symlink()
    wired = secrets_file.exists() and (symlink_target or secrets_file.is_file())
    if wired:
        line("OK", "~/.gameplan/.env.secrets is readable")
    else:
        line("YELLOW", "secrets not wired — `gameplan secrets wire <path>`")
        any_yellow = True

    # --- DB ---
    print("")
    print("Database")
    db_parent = db_path.parent
    if not db_parent.exists():
        line("YELLOW", f"DB parent dir missing: {db_parent}")
        any_yellow = True
    else:
        line("OK", f"DB parent writable: {db_parent}")
    if db_path.exists():
        try:
            db = GameplanDB(db_path)
            runs = db.list_runs(limit=1)
            line(
                "OK",
                f"DB readable: {db_path} ({db_path.stat().st_size:,} bytes)",
            )
            db.close()
        except Exception as e:
            line("RED", f"DB corrupt or unreadable: {e}")
    else:
        line(
            "YELLOW",
            f"DB not yet created: {db_path} (will be created on first run)",
        )
        any_yellow = True

    # --- migrations ---
    if db_path.exists():
        try:
            diag = migration_diagnostics(db_path)
            if diag["current"]:
                line(
                    "OK",
                    f"schema at v{diag['user_version']} "
                    f"(target v{diag['target_version']})",
                )
            else:
                line(
                    "YELLOW",
                    f"schema at v{diag['user_version']}, "
                    f"{len(diag['pending'])} migration(s) pending",
                )
                any_yellow = True
        except Exception as e:
            line("RED", f"migration check failed: {e}")

    # --- profiles dir ---
    print("")
    print("Plans + profiles")
    plans_dir = (
        Path(args.plans_dir) if getattr(args, "plans_dir", None)
        else Path(os.environ.get("GAMEPLAN_PLANS_DIR", "") or DEFAULT_PLANS_DIR)
    )
    profiles_dir = (
        Path(args.profiles_dir) if getattr(args, "profiles_dir", None)
        else Path(os.environ.get("GAMEPLAN_PROFILES_DIR", "") or DEFAULT_PROFILES_DIR)
    )
    for label, d in [("plans", plans_dir), ("profiles", profiles_dir)]:
        if not d.exists():
            line("YELLOW", f"{label} dir missing: {d}")
            any_yellow = True
            continue
        try:
            files = list(d.glob("*.yaml"))
            line("OK", f"{label} dir {d} ({len(files)} file(s))")
        except Exception as e:
            line("RED", f"{label} dir unreadable: {d}: {e}")

    # --- locks ---
    print("")
    print("Locks")
    locks_dir = (
        Path(args.locks_dir) if getattr(args, "locks_dir", None)
        else Path(os.environ.get("GAMEPLAN_LOCKS_DIR", "") or DEFAULT_LOCKS_DIR)
    )
    if not locks_dir.exists():
        line("OK", f"locks dir empty: {locks_dir}")
    else:
        try:
            locks = Lockfile.list_all(locks_dir)
            stale = [l for l in locks if l.is_stale()]
            if stale:
                line(
                    "YELLOW",
                    f"{len(stale)} stale lockfile(s) in {locks_dir} — "
                    f"`gameplan locks clean`",
                )
                any_yellow = True
            else:
                line("OK", f"0 stale locks ({len(locks)} active)")
        except Exception as e:
            line("RED", f"locks check failed: {e}")

    print("")
    # --- step registry (#204) ---
    # Diff the filesystem against the live registry so step files
    # that exist on disk but aren't imported into __init__.py (so
    # their @step decorator never runs) surface as RED instead of
    # silently breaking at plan-parse time.
    print("Step registry")
    try:
        from gameplan.step_registry import (
            find_unregistered_steps,
            measure_discovery_latency_ms,
        )
        declared, unregistered = find_unregistered_steps()
        if not declared:
            line(
                "YELLOW",
                "0 step type(s) registered — check that "
                "src/gameplan/steps/__init__.py imports all step modules",
            )
        elif unregistered:
            names = ", ".join(sorted(unregistered))
            line(
                "RED",
                f"{len(unregistered)} step file(s) not registered: "
                f"{names} — add to src/gameplan/steps/__init__.py",
            )
        else:
            # Latency assertion (spec: <100ms for 30-file tree).
            latency = measure_discovery_latency_ms()
            if latency > 100.0:
                line(
                    "YELLOW",
                    f"{len(declared)} step type(s) registered "
                    f"(discovery took {latency:.0f}ms, expected <100ms)",
                )
            else:
                line("OK", f"{len(declared)} step type(s) registered")
    except Exception as e:
        line("RED", f"step registry check failed: {e}")

    print("")
    # --- vendored openspec bin ---
    # Cheap check: try resolving the bin path. Mirrors the v2 GUI's
    # openspec version probe; surfaces missing v2/node_modules to
    # operators who never use the GUI but want `gameplan openspec …`.
    print("Vendored OpenSpec bin")
    try:
        from gameplan import openspec as _openspec_mod
        bin_path = _openspec_mod.resolve_openspec_bin()
        line("OK", f"{bin_path}")
    except FileNotFoundError:
        line(
            "YELLOW",
            "vendored openspec bin not found (run `cd v2 && pnpm install` "
            "or set OPENSPEC_BIN=<path>)",
        )
        any_yellow = True

    print("")
    if any_red:
        print("doctor: RED — see above")
        return 1
    if any_yellow:
        print("doctor: YELLOW — system usable, see warnings above")
        return 0
    print("doctor: GREEN — system is healthy")
    return 0


def cmd_state_backup(args: argparse.Namespace) -> int:
    """#156: backup the state DB to a destination path.

    Atomic via SQLite's online backup API — safe to call while
    the runner is writing. Default destination is
    ~/.local/share/gameplan/backups/state-<timestamp>.db.
    """
    from datetime import datetime
    from pathlib import Path
    import os as _os

    from gameplan.core.sqlite import DEFAULT_DB_PATH, GameplanDB

    # #156: prefer --db, then $GAMEPLAN_DB, then DEFAULT_DB_PATH.
    # Mirrors how every other subcommand resolves the DB path.
    if getattr(args, "db", None):
        src_path = Path(args.db).expanduser()
    elif _os.environ.get("GAMEPLAN_DB"):
        src_path = Path(_os.environ["GAMEPLAN_DB"]).expanduser()
    else:
        src_path = DEFAULT_DB_PATH
    if not src_path.is_file():
        print(f"state-backup: ERROR — state DB not found: {src_path}", file=sys.stderr)
        return 1
    if getattr(args, "out", None):
        dest = Path(args.out).expanduser()
    else:
        ts = datetime.now().strftime("%Y%m%dT%H%M%S")
        backup_dir = src_path.parent / "backups"
        dest = backup_dir / f"state-{ts}.db"

    db = GameplanDB(src_path)
    try:
        db.backup_to(dest)
    except Exception as e:
        print(f"state-backup: ERROR — {e}", file=sys.stderr)
        return 1
    finally:
        db.close()
    size_kb = dest.stat().st_size / 1024
    print(f"state-backup: wrote {dest} ({size_kb:.1f} KB)")
    print(f"Next: to restore → gameplan state restore {dest}")
    return 0


def cmd_state_restore(args: argparse.Namespace) -> int:
    """#156: restore the state DB from a backup file.

    Atomic via tempfile + Path.replace() — readers never see a
    partial write. The operator is asked to confirm unless --yes.
    """
    from pathlib import Path
    import os as _os

    from gameplan.core.sqlite import DEFAULT_DB_PATH, GameplanDB

    backup = Path(args.backup).expanduser()
    if not backup.is_file():
        print(f"state-restore: ERROR — backup not found: {backup}", file=sys.stderr)
        return 1
    # #156: prefer --db, then $GAMEPLAN_DB, then DEFAULT_DB_PATH.
    if getattr(args, "db", None):
        dest = Path(args.db).expanduser()
    elif _os.environ.get("GAMEPLAN_DB"):
        dest = Path(_os.environ["GAMEPLAN_DB"]).expanduser()
    else:
        dest = DEFAULT_DB_PATH

    if not getattr(args, "yes", False):
        print(f"state-restore: about to OVERWRITE {dest}")
        print(f"  with backup: {backup} ({backup.stat().st_size / 1024:.1f} KB)")
        # M4: skip the prompt when stdin is not a TTY (cron, piped
        # input, CI). The user-passed --yes flag is the explicit
        # override; in non-interactive contexts we err on the side of
        # safety and refuse rather than hang waiting for stdin that
        # will never deliver a response.
        if not sys.stdin.isatty():
            print(
                "state-restore: refusing without --yes (stdin is not a TTY); "
                "rerun with --yes to confirm.",
                file=sys.stderr,
            )
            return 1
        try:
            ans = input("Continue? [y/N] ")
        except (EOFError, KeyboardInterrupt):
            ans = "n"
        if ans.strip().lower() not in ("y", "yes"):
            print("state-restore: cancelled")
            return 1

    try:
        GameplanDB.restore_from(backup, dest)
    except Exception as e:
        print(f"state-restore: ERROR — {e}", file=sys.stderr)
        return 1

    print(f"state-restore: restored {dest}")
    print(f"Next: gameplan doctor  (run a sanity check)")
    print(f"Next: gameplan runs list --limit 5  (peek at the data)")
    return 0


def cmd_secrets_check(args: argparse.Namespace) -> int:
    """Issue #163: report whether secrets are wired.

    Read-only — returns 0 if `~/.gameplan/.env.secrets` resolves to
    a readable file (either directly or via symlink), 1 otherwise.
    Mirrors `wireSecrets`/`checkSecrets` in the v2 Tauri GUI so the
    CLI and the GUI share one notion of "wired".
    """
    from pathlib import Path

    secrets_file = Path("~/.gameplan/.env.secrets").expanduser()
    symlink_target = secrets_file.is_symlink()
    wired = secrets_file.exists() and (symlink_target or secrets_file.is_file())
    if wired:
        target = secrets_file.resolve()
        print(f"wired: true ({target})")
        return 0
    print("wired: false", file=sys.stderr)
    print(
        f"hint: gameplan secrets wire <path>   (currently checking {secrets_file})",
        file=sys.stderr,
    )
    return 1


def cmd_secrets_wire(args: argparse.Namespace) -> int:
    """Issue #163: symlink `~/.gameplan/.env.secrets` to <path>.

    Mirrors the v2 GUI's `wire_secrets` Tauri command (commands.rs:236)
    so operators can manage secrets from either surface. The symlink
    lives at the cwd-independent env-chain path that load_secrets.py
    checks second.

    Refuses to overwrite an existing symlink unless --force is passed.
    After wiring, re-runs `_load_secrets()` so the keys are visible to
    any subcommand invoked later in the same process — important for
    shell pipelines like `gameplan secrets wire … && gameplan runs list`.
    """
    from pathlib import Path

    from gameplan.load_secrets import load_once as _load_secrets_impl

    source = Path(args.path).expanduser()
    # 1. absolute + existing + readable
    if not source.is_absolute():
        print(
            f"secrets-wire: ERROR — path must be absolute: {source}",
            file=sys.stderr,
        )
        return 2
    if not source.exists():
        print(
            f"secrets-wire: ERROR — source does not exist: {source}",
            file=sys.stderr,
        )
        return 2
    if not source.is_file():
        print(
            f"secrets-wire: ERROR — source is not a file: {source}",
            file=sys.stderr,
        )
        return 2
    try:
        with open(source) as _f:
            _f.read(1)
    except OSError as e:
        print(
            f"secrets-wire: ERROR — source is not readable: {source} ({e})",
            file=sys.stderr,
        )
        return 2

    target = Path("~/.gameplan/.env.secrets").expanduser()
    # 2. refuse to clobber an existing symlink without --force
    if target.is_symlink() and not getattr(args, "force", False):
        existing = target.resolve()
        print(
            f"secrets-wire: ERROR — {target} already exists "
            f"(points at {existing}). Pass --force to replace.",
            file=sys.stderr,
        )
        return 1

    # 3. create ~/.gameplan/ if needed
    target.parent.mkdir(parents=True, exist_ok=True)

    # Replace any pre-existing symlink or regular file at the target.
    # symlink_metadata() detects broken links too; remove_file on a
    # symlink removes the link, not the target.
    if target.exists() or target.is_symlink():
        try:
            target.unlink()
        except IsADirectoryError:
            print(
                f"secrets-wire: ERROR — {target} is a directory, refusing to clobber",
                file=sys.stderr,
            )
            return 1

    try:
        target.symlink_to(source.resolve())
    except OSError as e:
        print(
            f"secrets-wire: ERROR — symlink {target} -> {source}: {e}",
            file=sys.stderr,
        )
        return 1

    # 4. re-load so subsequent commands in the same process see new keys
    loaded = _load_secrets_impl(verbose=False)
    if loaded:
        print(
            f"secrets-wire: loaded {len(loaded)} key(s) into env: "
            + ", ".join(loaded),
            file=sys.stderr,
        )

    # 4. print resulting symlink status to stderr (per task spec)
    print(
        f"secrets-wire: {target} -> {target.resolve()}",
        file=sys.stderr,
    )
    return 0


def cmd_locks_list(args: argparse.Namespace) -> int:
    """List active locks.

    Issue #135: when there are no active locks, print a clear
    "system is healthy" line so the operator can distinguish the
    quiet state from a silently-broken command. With `--stale`,
    show only stale locks (>1h old or held by a dead PID).
    """
    from gameplan.core.lockfile import DEFAULT_LOCKS_DIR, Lockfile
    locks = Lockfile.list_all(DEFAULT_LOCKS_DIR)
    if not locks:
        print("0 active locks — system is healthy.")
        return 0
    if args.stale:
        stale = [l for l in locks if l.is_stale()]
        if not stale:
            print("0 stale locks — all held locks are live.")
            return 0
        for lock in stale:
            print(f"{lock.path}  (stale)")
        return 0
    print(f"{len(locks)} active lock{'s' if len(locks) != 1 else ''}:")
    for lock in locks:
        print(f"  {lock.path}")
    return 0


def cmd_locks_clean(args: argparse.Namespace) -> int:
    """Clean stale locks."""
    from gameplan.core.lockfile import DEFAULT_LOCKS_DIR, Lockfile
    n = Lockfile.clean_stale(DEFAULT_LOCKS_DIR)
    print(f"removed {n} stale lock(s)")
    return 0


# Exit code for lock contention. BSD sysexits.h reserves 75 for
# "temp failure; try again later" — using a standard code lets shell
# scripts case on it without parsing stderr.
EX_TEMPFAIL = 75


# ---------------------------------------------------------------------------
# gameplan openspec — wrapper around the vendored @fission-ai/openspec CLI
# ---------------------------------------------------------------------------
#
# This is the Python CLI mirror of the Tauri commands in
# v2/src-tauri/src/openspec.rs. The vendored bin (1.13.x) is the single
# source of truth; we don't reimplement openspec, we just expose its
# commands as first-class gameplan subcommands. The REPL surface
# (`openspec chat`) intentionally lives in a separate task.

def _openspec_resolve_path(args: argparse.Namespace) -> Path:
    """Resolve the project root for an `openspec` subcommand.

    Precedence:
        1. explicit PATH positional arg, if any
        2. --project-dir global flag
        3. cwd

    Returns the absolute, canonicalized path (or cwd-as-is if it doesn't
    exist yet — `openspec init` creates the dir on first run).
    """
    explicit = getattr(args, "path", None)
    project_dir = getattr(args, "project_dir", None)
    if explicit:
        return Path(explicit).expanduser().resolve()
    if project_dir:
        return Path(project_dir).expanduser().resolve()
    return Path.cwd().resolve()


def _openspec_run(args: argparse.Namespace, fn, *extra_args, **kwargs) -> int:
    """Common run path for every `openspec …` subcommand.

    Builds the OpenspecCli, calls `fn(cli, *extra_args, **kwargs)`,
    renders the result to stdout. Errors:
      * FileNotFoundError (bin missing) -> exit 1 with the message.
      * RuntimeError (bin exited non-zero) -> exit 1 with the message.
      * ValueError (bad change name / artifact path) -> exit 2.
    Other exceptions bubble (treated as bugs).
    """
    from gameplan import openspec as _openspec

    try:
        cli_obj = _openspec.OpenspecCli(_openspec_resolve_path(args))
        result = fn(cli_obj, *extra_args, **kwargs)
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        print(
            "hint: run `gameplan openspec bin` to see the resolved bin path; "
            "set OPENSPEC_BIN=<path> to override.",
            file=sys.stderr,
        )
        return 1
    except RuntimeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    _openspec_emit(result)
    return 0


def _openspec_emit(result: object) -> None:
    """Render an OpenspecCli result to stdout.

    Strings are printed raw. Dicts/lists are JSON-serialized with indent=2
    so the operator sees structure (the bin's --json output uses 2-space
    indent). None prints nothing.
    """
    import json as _json

    if result is None:
        return
    if isinstance(result, str):
        sys.stdout.write(result)
        if not result.endswith("\n"):
            sys.stdout.write("\n")
        return
    sys.stdout.write(_json.dumps(result, indent=2))
    sys.stdout.write("\n")


def cmd_openspec_bin(args: argparse.Namespace) -> int:
    """`gameplan openspec bin` — print the resolved bin path.

    Mirrors `rustc --print sysroot` / `go env GOROOT`. Useful for
    diagnostics, Makefile targets, and `which`-style scripts. Reads
    $OPENSPEC_BIN at call time so the operator can verify an override
    is being honored.
    """
    from gameplan import openspec as _openspec

    try:
        bin_path = _openspec.resolve_openspec_bin()
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(str(bin_path))
    return 0


def cmd_openspec_init(args: argparse.Namespace) -> int:
    """`gameplan openspec init [PATH]` — `openspec init <path> --tools hermes`.

    Sensible defaults for our use case: `--tools hermes` (the only tool
    the gameplan pipeline actually wires up), `--no-animation` (no TTY
    flicker in CI), `--force` (idempotent re-runs). Forwards any extra
    flags via `--` passthrough if needed.
    """
    from gameplan import openspec as _openspec

    extra: list[str] = []
    if getattr(args, "tools", None):
        extra.extend(["--tools", args.tools])
    if getattr(args, "language", None):
        extra.extend(["--language", args.language])
    if getattr(args, "force", False):
        extra.append("--force")
    extra.append("--no-animation")

    return _openspec_run(args, lambda cli: cli.init(extra))


def cmd_openspec_list(args: argparse.Namespace) -> int:
    """`gameplan openspec list [--specs] [PATH]` — list changes (default) or specs.

    Default shape: parse the bin's --json output and pretty-print it.
    `--raw` skips parsing and prints stdout verbatim (rare; for
    debugging). `--specs` switches the bin's mode and renders the
    result as a 2-column tab-delimited table (id\tpurpose) instead
    of a raw JSON dump, matching what the v2 GUI's specs tab shows.

    The `--specs` branch deliberately bypasses `_openspec_run` (which
    auto-prints the result via `_openspec_emit`) so we can render
    the table ourselves. The bin is still invoked through
    `OpenspecCli.list_specs` so resolution, telemetry silencing, and
    error handling all go through the same code path.
    """
    from gameplan import openspec as _openspec

    if getattr(args, "specs", False):
        try:
            cli_obj = _openspec.OpenspecCli(_openspec_resolve_path(args))
            result = cli_obj.list_specs()
        except FileNotFoundError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        except RuntimeError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        # The bin's --json output for --specs is a list of objects; render
        # as a 2-column table when the shape permits, fall back to JSON.
        if isinstance(result, list) and all(
            isinstance(r, dict) and "id" in r for r in result
        ):
            rows: list[tuple[str, str]] = []
            for entry in result:
                purpose = entry.get("purpose") or entry.get("name") or ""
                rows.append((str(entry["id"]), str(purpose)))
            print(_openspec.format_two_column(rows, ("SPEC ID", "PURPOSE")))
            return 0
        # Fallback: render the result with the standard emitter.
        _openspec_emit(result)
        return 0

    # Default: changes. The CLI default is JSON; `--no-json` / `--raw`
    # skip --json so the bin emits human-readable text.
    json_output = getattr(args, "json_output", True)
    if getattr(args, "raw", False):
        json_output = False
    return _openspec_run(
        args,
        lambda cli: cli.list_changes(json_output=json_output),
    )


def cmd_openspec_new(args: argparse.Namespace) -> int:
    """`gameplan openspec new <name> [PATH]` — scaffold a new change.

    Calls `openspec new change <name>` then materializes the empty
    artifact files (proposal.md, design.md, tasks.md) with the bin's
    template content via `openspec instructions <artifact>`. The
    scaffolded files are what the v2 GUI's editor opens on a new change.
    """
    from gameplan import openspec as _openspec

    description = getattr(args, "description", None)
    goal = getattr(args, "goal", None)
    return _openspec_run(
        args,
        lambda cli: cli.new_change_scaffolded(
            args.name, description=description, goal=goal,
        ),
    )


def cmd_openspec_validate(args: argparse.Namespace) -> int:
    """`gameplan openspec validate [<name>|--all] [PATH]`.

    Default target is --all (validates every active change + spec).
    The bin's validate command takes the item name positionally
    (NOT --change); this matches the v2 GUI's validate button.

    `target` is the change name; `path` is the project root. If
    `target` looks like an absolute path, we treat it as a misordered
    PATH and swap, since `gameplan openspec validate <path>` is the
    natural "validate this project" shape that operators reach first.
    """
    from gameplan import openspec as _openspec

    target = getattr(args, "target", None)
    project_path = getattr(args, "path", None)
    # Detect a misordered positional: target looks like an absolute path.
    if target and (
        target.startswith("/")
        or target.startswith("~")
        or Path(target).expanduser().is_absolute()
    ):
        project_path = target
        target = None
    if target is None:
        target = "--all"
    # Honor --all explicitly (even with a name, though it's redundant).
    if getattr(args, "all", False):
        target = "--all"
    # Patch the swapped path back onto args so _openspec_resolve_path sees it.
    args.path = project_path
    return _openspec_run(args, lambda cli: cli.validate(target))


def cmd_openspec_archive(args: argparse.Namespace) -> int:
    """`gameplan openspec archive <name> [PATH]` — archive a completed change."""
    from gameplan import openspec as _openspec

    return _openspec_run(args, lambda cli: cli.archive(args.name))


def cmd_openspec_show(args: argparse.Namespace) -> int:
    """`gameplan openspec show <name> [PATH]` — show one change or spec."""
    from gameplan import openspec as _openspec

    item_type = getattr(args, "type", None)
    return _openspec_run(args, lambda cli: cli.show(args.name, item_type=item_type))


def cmd_openspec_write(args: argparse.Namespace) -> int:
    """`gameplan openspec write <change> <file> [-|--from-file FILE]`.

    Body source:
      * stdin (default when not a TTY)
      * `--from-file PATH` -> read the named file

    Refuses traversal in `<change>` and `<file>` (mirrors the Rust
    `openspec_write_artifact_at` guard). The change-name check fires
    BEFORE any stdin read so a bad name never blocks on a missing
    pipe (the prior shape would hang waiting for stdin on a TTY).
    """
    from gameplan import openspec as _openspec

    # Validate before reading stdin so a malformed command never blocks.
    try:
        _openspec._validate_change_name(args.change)
        _openspec._validate_artifact_path(args.file)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    from_file = getattr(args, "from_file", None)
    if from_file:
        contents = Path(from_file).expanduser().read_text()
    else:
        # Default to stdin. If stdin is a TTY and no --from-file was
        # passed, refuse with a clear hint rather than blocking on
        # input() (subprocess.Popen reads stdin to EOF, which would
        # hang forever here).
        if sys.stdin.isatty():
            print(
                "error: no body supplied. Pipe via stdin or pass --from-file PATH.",
                file=sys.stderr,
            )
            return 2
        contents = sys.stdin.read()

    return _openspec_run(
        args,
        lambda cli: cli.write(args.change, args.file, contents),
    )


def cmd_openspec_chat(args: argparse.Namespace) -> int:
    """Thin shim — `gameplan openspec chat <repo> <issue> ...`.

    All real work lives in `gameplan.openspec_chat.cmd_openspec_chat`
    so the REPL stays a single, testable file. We import lazily here
    so opening `--help` on any other subcommand doesn't pay the
    `readline` / `hermes` import cost.
    """
    from gameplan import openspec_chat as _chat

    return _chat.cmd_openspec_chat(args)


def _add_openspec_subparser(sub) -> None:
    """Register the `gameplan openspec` subcommand family.

    `--project-dir` is duplicated on each sub-subparser (argparse does
    not propagate parent args to grandchild subparsers — verified
    experimentally; using `parents=[...]` would also work but adds a
    parser object that shows up in --help output).

    The help text on the parent parser references `gameplan openspec bin`
    so operators who don't know where the vendored bin lives can find
    it without reading source.
    """
    # Common args shared by every sub-subcommand. We attach them
    # individually rather than via `parents=` so each subparser's --help
    # only shows the args it actually accepts.
    def _add_project_dir(parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--project-dir", type=Path, default=None,
            help="local project root. Default: search ~/<repo>, "
                 "~/<repo>_repo, ~/dev/<repo> in order; first "
                 "existing directory wins.",
        )

    openspec_p = sub.add_parser(
        "openspec",
        help="wrapper around the vendored @fission-ai/openspec CLI. "
             "`gameplan openspec bin` shows the resolved bin path.",
        description=(
            "Thin Python wrapper around the vendored @fission-ai/openspec "
            "CLI in v2/node_modules. Subcommands:\n"
            "  init [PATH]                 initialize openspec in PATH\n"
            "  list [--specs] [PATH]       list active changes (or specs)\n"
            "  new <name> [PATH]           scaffold a new change\n"
            "  validate [<name>|--all]     validate one or all changes\n"
            "  archive <name> [PATH]       archive a completed change\n"
            "  write <change> <file>       write a change artifact from stdin\n"
            "  show <name> [PATH]          show a change or spec\n"
            "  chat <repo> <issue>         REPL for the planning chat\n"
            "  bin                         print the resolved openspec bin path\n"
            "\n"
            "All subcommands take an optional PATH (defaults to --project-dir "
            "or cwd) and honor --project-dir the same way `gameplan run` does. "
            "Override the vendored bin via the OPENSPEC_BIN env var."
        ),
    )

    openspec_sub = openspec_p.add_subparsers(dest="openspec_cmd", required=True)

    # init
    init_p = openspec_sub.add_parser(
        "init", help="initialize openspec in PATH (default: cwd).",
    )
    _add_project_dir(init_p)
    init_p.add_argument(
        "path", nargs="?", default=None,
        help="project root to initialize. Default: --project-dir or cwd.",
    )
    init_p.add_argument(
        "--tools", default="hermes",
        help="configure AI tools non-interactively (default: hermes)",
    )
    init_p.add_argument(
        "--language", default=None,
        help="write new openspec artifacts in this language",
    )
    init_p.add_argument(
        "--force", action="store_true",
        help="auto-cleanup legacy files without prompting",
    )
    init_p.set_defaults(handler=cmd_openspec_init)

    # list
    list_p = openspec_sub.add_parser(
        "list",
        help="list active changes (or specs with --specs). "
             "Default: pretty-printed JSON from `openspec list --json`.",
    )
    _add_project_dir(list_p)
    list_p.add_argument(
        "path", nargs="?", default=None,
        help="project root. Default: --project-dir or cwd.",
    )
    list_p.add_argument(
        "--specs", action="store_true",
        help="list specs instead of changes (renders as 2-col table)",
    )
    list_p.add_argument(
        "--json", dest="json_output", action="store_true", default=True,
        help="(default) parse the bin's --json output. Disable with --no-json.",
    )
    list_p.add_argument(
        "--no-json", dest="json_output", action="store_false",
        help="skip --json and print the bin's raw stdout (human-readable).",
    )
    list_p.add_argument(
        "--raw", action="store_true",
        help="alias for --no-json (kept for back-compat with early shells).",
    )
    list_p.set_defaults(handler=cmd_openspec_list)

    # new
    new_p = openspec_sub.add_parser(
        "new",
        help="scaffold a new change: `openspec new change <name>` plus "
             "empty proposal/design/tasks templates.",
    )
    _add_project_dir(new_p)
    new_p.add_argument("name", help="change name (letters/digits/dashes)")
    new_p.add_argument(
        "path", nargs="?", default=None,
        help="project root. Default: --project-dir or cwd.",
    )
    new_p.add_argument(
        "--description", default=None,
        help="description to add to README.md",
    )
    new_p.add_argument(
        "--goal", default=None,
        help="optional goal metadata to store with the change",
    )
    new_p.set_defaults(handler=cmd_openspec_new)

    # validate
    validate_p = openspec_sub.add_parser(
        "validate",
        help="validate one change (<name>) or all (default: --all).",
    )
    _add_project_dir(validate_p)
    validate_p.add_argument(
        "target", nargs="?", default=None,
        help="change name to validate. Default: --all",
    )
    validate_p.add_argument(
        "--all", action="store_true",
        help="validate every active change + spec (default)",
    )
    validate_p.add_argument(
        "path", nargs="?", default=None,
        help="project root. Default: --project-dir or cwd.",
    )
    validate_p.set_defaults(handler=cmd_openspec_validate)

    # archive
    archive_p = openspec_sub.add_parser(
        "archive",
        help="archive a completed change (writes long-lived specs).",
    )
    _add_project_dir(archive_p)
    archive_p.add_argument("name", help="change name to archive")
    archive_p.add_argument(
        "path", nargs="?", default=None,
        help="project root. Default: --project-dir or cwd.",
    )
    archive_p.set_defaults(handler=cmd_openspec_archive)

    # write
    write_p = openspec_sub.add_parser(
        "write",
        help="write a change artifact (body from stdin or --from-file).",
    )
    _add_project_dir(write_p)
    write_p.add_argument("change", help="change name (refuses traversal)")
    write_p.add_argument("file", help="artifact path, e.g. proposal.md")
    write_p.add_argument(
        "path", nargs="?", default=None,
        help="project root. Default: --project-dir or cwd.",
    )
    write_p.add_argument(
        "--from-file", dest="from_file", default=None, metavar="PATH",
        help="read body from PATH instead of stdin",
    )
    write_p.set_defaults(handler=cmd_openspec_write)

    # show
    show_p = openspec_sub.add_parser(
        "show", help="show one change or spec as JSON.",
    )
    _add_project_dir(show_p)
    show_p.add_argument("name", help="change or spec name")
    show_p.add_argument(
        "--type", choices=["change", "spec"], default=None,
        help="disambiguate when name could be either",
    )
    show_p.add_argument(
        "path", nargs="?", default=None,
        help="project root. Default: --project-dir or cwd.",
    )
    show_p.set_defaults(handler=cmd_openspec_show)

    # bin — no --project-dir (it doesn't take a path). Keeps the
    # subparser surface minimal.
    bin_p = openspec_sub.add_parser(
        "bin",
        help="print the resolved openspec bin path (honors OPENSPEC_BIN).",
    )
    bin_p.set_defaults(handler=cmd_openspec_bin)

    # chat — terminal REPL for the planning chat. Joins the same JSONL
    # log the GUI's IssuePlanner reads/writes (see
    # `gameplan.planning_session`). Step 4 of the planning-workflow gap.
    chat_p = openspec_sub.add_parser(
        "chat",
        help="terminal REPL for the planning chat. Reads/writes the "
             "same JSONL log the GUI uses, so a conversation started "
             "in the GUI can be resumed in the CLI and vice versa.",
        description=(
            "Open a Read-Eval-Print loop for one issue's planning "
            "chat. On a fresh session, sends a kickoff prompt to the "
            "model (issue body + optional openspec change) and writes "
            "both the user and assistant turns to the JSONL log. On "
            "a resumed session, prints the past transcript and waits "
            "for the operator's next message.\n\n"
            "Type :q (or Ctrl-D / Ctrl-C) to exit. Empty input is "
            "ignored (no LLM call, no log append).\n\n"
            "The on-disk log path is:\n"
            "  ~/.gameplan/planning-sessions/<owner>/<repo>/<issue>.jsonl\n\n"
            "Both this REPL and the GUI's IssuePlanner read and write "
            "the same file, so a conversation is portable across "
            "surfaces."
        ),
    )
    chat_p.add_argument(
        "repo",
        help="owner/name of the GitHub repository (e.g. example/project)",
    )
    chat_p.add_argument(
        "issue",
        help="issue number (integer)",
    )
    chat_p.add_argument(
        "--profile", default=None,
        help="profile name from --profiles-dir. Default: 'default' if "
             "present, else the first alphabetical profile.",
    )
    chat_p.add_argument(
        "--model", default=None, metavar="PROVIDER/SLUG",
        help="override the profile's model for this session only "
             "(e.g. minimax/MiniMax-M3). Does not write back to the "
             "profile YAML.",
    )
    chat_p.add_argument(
        "--change-name", default=None, metavar="NAME",
        help="seed the change_name field on every subsequent append "
             "(e.g. issue-174-renaming-thing). The GUI's IssuePlanner "
             "reads this on reload.",
    )
    chat_p.add_argument(
        "--cwd", default=None, metavar="PATH",
        help="local repo checkout. Default: search ~/dev/<repo>, "
             "~/<repo>, ~/<repo>_repo in order; first existing "
             "directory wins.",
    )
    chat_p.add_argument(
        "--profiles-dir", default=str(Path("~/.gameplan/profiles").expanduser()),
        help="directory of profile YAMLs (default: ~/.gameplan/profiles)",
    )
    chat_p.add_argument(
        "--max-turns", type=int, default=0,
        help="exit after N operator turns (0 = unbounded). Useful for "
             "scripts that want 'ask 3 questions then stop'.",
    )
    chat_p.set_defaults(handler=cmd_openspec_chat)


def cmd_locks_acquire(args: argparse.Namespace) -> int:
    """Acquire a lockfile. Default behavior: fail if a live holder exists.

    With --steal, unconditionally overwrite any existing lockfile entry
    (live or stale) with the current PID. The prior PID is logged at
    INFO level so the takeover is auditable.

    Auto-generates a run_id (datetime-based) so the CLI path doesn't
    require callers to pass one. For the real gameplan run path, see
    the sibling change `run-on-lock-flag`.
    """
    from datetime import datetime, timezone
    from gameplan.core.lockfile import DEFAULT_LOCKS_DIR, Lockfile, LockfileHeld

    locks_dir = Path(args.locks_dir).expanduser() if getattr(args, "locks_dir", None) else DEFAULT_LOCKS_DIR
    lock = Lockfile(project=args.project, ticket_id=args.ticket, locks_dir=locks_dir)
    run_id = datetime.now(timezone.utc).strftime("cli-%Y%m%dT%H%M%S")
    try:
        if args.steal:
            lock.steal(run_id=run_id)
        else:
            lock.acquire(run_id=run_id, on_lock="fail")
    except LockfileHeld as e:
        print(f"error: {e}", file=__import__("sys").stderr)
        return EX_TEMPFAIL
    print(lock.path)
    return 0


def cmd_locks_release(args: argparse.Namespace) -> int:
    """Release a lockfile by path.

    Per the spec, prints a warning if the lockfile's recorded PID
    does not match the caller's PID (catches the typo where an operator
    typed the wrong path) but still removes the file. The
    --force flag exists for shell scripts that want to silence the
    warning.
    """
    import json
    import os
    import sys

    path = Path(args.path).expanduser()
    if not path.exists():
        print(f"error: lockfile not found: {path}", file=sys.stderr)
        return 1
    # Read PID without instantiating a Lockfile (which would compute
    # path from project/ticket — we already have the path).
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError) as e:
        print(f"error: lockfile unreadable: {e}", file=sys.stderr)
        return 1
    pid = data.get("pid")
    if pid and pid != os.getpid() and not args.force:
        print(
            f"warning: lockfile was held by PID {pid} (you are PID {os.getpid()}). "
            f"Removing anyway; pass --force to silence this warning.",
            file=sys.stderr,
        )
    path.unlink(missing_ok=True)
    print(f"released {path}")
    return 0


def cmd_locks_show(args: argparse.Namespace) -> int:
    """Print PID, ISO timestamp, age (seconds), and staleness for a lockfile."""
    import json
    import os
    import sys
    from datetime import datetime, timezone

    path = Path(args.path).expanduser()
    if not path.exists():
        print(f"error: lockfile not found: {path}", file=sys.stderr)
        return 1
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError) as e:
        print(f"error: lockfile unreadable: {e}", file=sys.stderr)
        return 1
    pid = data.get("pid")
    host = data.get("host", "?")
    run_id = data.get("run_id", "?")
    created_str = data.get("created_at", "")
    age_s = ""
    if created_str:
        try:
            created = datetime.fromisoformat(created_str)
            age_s = f"{(datetime.now(timezone.utc) - created).total_seconds():.0f}s"
        except ValueError:
            pass
    # Reuse Lockfile.is_pid_alive (no setter needed; we just check the PID).
    from gameplan.core.lockfile import Lockfile
    state = "LIVE" if pid and Lockfile.is_pid_alive(Lockfile(project="x", ticket_id=0), pid) else "STALE"
    print(f"path: {path}")
    print(f"pid:  {pid}")
    print(f"host: {host}")
    print(f"run_id: {run_id}")
    print(f"created_at: {created_str}  (age: {age_s})")
    print(f"state: {state}")
    return 0


def cmd_cost(args: argparse.Namespace) -> int:
    """Show cost ledger rollups.

    Default (no args): current-month per-profile rollup.
    --month YYYY-MM: a specific month.
    --by ticket: group by run_id (ticket_id from the runs table).
    <ticket>: legacy per-ticket total (back-compat path).

    Subcommand:
      --budget <run-id>:  show per-profile budget cap vs spent for a
                          specific run (#93). Note: implemented as a
                          flag rather than a `cost budget` subcommand
                          to preserve the legacy `gameplan cost
                          <ticket>` positional shape.
    """
    import os
    from datetime import datetime, timezone
    from gameplan.core.sqlite import GameplanDB, DEFAULT_DB_PATH
    from gameplan.profile_loader import ProfileLoader

    # Resolve the DB path. Same env-var precedence as cmd_run.
    db_path = args.db or os.environ.get("GAMEPLAN_DB", "")
    if not db_path:
        db_path = str(DEFAULT_DB_PATH)

    db = GameplanDB(db_path)
    try:
        # #93: --budget <run-id> flag path. Flag (not subcommand) so
        # the legacy `gameplan cost <ticket>` positional still parses
        # — argparse picks the subparser choice before the optional
        # positional, which broke that legacy shape.
        if getattr(args, "budget_run_id", None):
            return _cost_budget(db, args.budget_run_id, args.profiles_dir)

        # Positional <ticket> takes precedence — back-compat with the
        # legacy per-ticket shape.
        if args.ticket is not None:
            total = db.cost_total(month=None)
            # Filter by ticket via a tiny query (cost_total doesn't
            # support ticket_id filter; use a separate SUM with a JOIN).
            total_by_ticket = db.cost_total_by_ticket(args.ticket)
            print(f"ticket {args.ticket}: ${total_by_ticket:.4f}")
            return 0

        # Rollup path: --month or current month, by profile (default) or ticket.
        month = args.month  # may be None -> current month
        if month is None:
            month = datetime.now(timezone.utc).strftime("%Y-%m")
        rollup = db.get_rollup(by=args.by, month=month)
        if not rollup:
            print(f"(no spend in {month})")
            return 0
        for key, amount in rollup.items():
            print(f"{key}\t${amount:.4f}")
        return 0
    finally:
        db.close()


def _cost_budget(db, run_id: str, profiles_dir: Path) -> int:
    """Per-profile budget vs spent for one run. Shows `over` for blown
    caps so the operator can decide to raise budget_usd or drop the
    step.

    Cost rows are attributed to the profile name written by the step
    (`profile_name` in the step record). Profiles with no cap
    (subscription / OAuth) are listed with a `-` in the cap column.
    Profiles that have a cap but never ran in this run show as 0/N.
    """
    # Inline import: this helper is called from cmd_cost before the
    # cmd_cost body has a chance to import ProfileLoader; doing the
    # import here keeps both paths self-contained.
    from gameplan.profile_loader import ProfileLoader

    if not run_id:
        print("error: cost budget requires <run-id>", file=sys.stderr)
        return 2
    run = db.get_run(run_id)
    if run is None:
        print(f"error: no run with id {run_id!r}", file=sys.stderr)
        return 2

    loader = ProfileLoader(profiles_dir)
    profile_names: set[str] = set()
    with db._conn() as conn:
        distinct_rows = conn.execute(
            "SELECT DISTINCT profile FROM cost_ledger WHERE run_id = ?",
            (run_id,),
        ).fetchall()
    for (name,) in distinct_rows:
        profile_names.add(name)

    budget_rows: list[tuple[str, str, float]] = []  # (profile, cap_str, spent)
    for name in sorted(profile_names):
        prof = loader.load(name)
        cap = prof.budget_usd if prof is not None else None
        with db._conn() as conn:
            spent = conn.execute(
                "SELECT COALESCE(SUM(amount_usd), 0) FROM cost_ledger "
                "WHERE run_id = ? AND profile = ?",
                (run_id, name),
            ).fetchone()[0]
        cap_str = f"${cap:.4f}" if cap is not None else "-"
        budget_rows.append((name, cap_str, float(spent)))

    print(f"run_id={run_id} status={run.status} cost=${run.cost_usd:.4f}")
    if not budget_rows:
        # #134: when the cost_ledger is empty for this run, the prior
        # shape printed only the header line and looked broken. Now we
        # tell the operator what to do next.
        print("no spend recorded for this run yet — cost rows appear here")
        print("as soon as the first step completes.")
        print(f"{'profile':<32}  {'cap':>10}  {'spent':>10}  status")
        print("  (no profile rows in cost_ledger for this run)")
        return 0
    print(f"{'profile':<32}  {'cap':>10}  {'spent':>10}  status")
    for name, cap_str, spent in budget_rows:
        prof = loader.load(name)
        cap = prof.budget_usd if prof is not None else None
        if cap is None:
            status = "no-cap"
        elif spent > cap:
            status = f"OVER by ${spent - cap:.4f}"
        elif spent >= cap * 0.8:
            status = "near cap"
        else:
            status = "ok"
        print(f"{name:<32}  {cap_str:>10}  ${spent:>9.4f}  {status}")
    return 0


# --- Argparse setup ---

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gameplan",
        description="modular multi-agent orchestrator (v1 CLI)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=False)

    # gameplan quickstart (#117) — top-level command, no subsubparser.
    # Lives alongside `run`, `plan`, `profile`, etc. so new users find it
    # when they run `gameplan --help` and see no obvious starting point.
    quickstart_p = sub.add_parser(
        "quickstart",
        help="scaffold a starter plan + profile + dirs (#117). "
             "Idempotent; safe to re-run.",
    )
    quickstart_p.add_argument(
        "--force", action="store_true",
        help="overwrite existing starter plan/profile if present",
    )
    quickstart_p.set_defaults(handler=cmd_quickstart)

    # #156: backup / restore the state DB.
    state_p = sub.add_parser(
        "state",
        help="backup or restore the state DB (#156). Use --yes to "
             "skip the restore confirmation prompt.",
    )
    state_sub = state_p.add_subparsers(dest="state_cmd", required=True)

    state_backup_p = state_sub.add_parser(
        "backup",
        help="write a snapshot of state.db to a backup path. "
             "Atomic; safe while the runner is writing.",
    )
    state_backup_p.add_argument(
        "--out", metavar="PATH",
        help="destination .db path. Default: "
             "~/.local/share/gameplan/backups/state-<timestamp>.db",
    )
    state_backup_p.add_argument(
        "--db", metavar="PATH",
        help="override source DB path. Default: ~/.local/share/gameplan/state.db",
    )
    state_backup_p.set_defaults(handler=cmd_state_backup)

    state_restore_p = state_sub.add_parser(
        "restore",
        help="replace state.db with a backup file. "
             "Atomic; uses tempfile + rename so readers never "
             "see a partial write. Prompts for confirmation "
             "unless --yes.",
    )
    state_restore_p.add_argument(
        "backup", metavar="PATH", help="path to a backup .db file",
    )
    state_restore_p.add_argument(
        "--db", metavar="PATH",
        help="override destination DB path. Default: "
             "~/.local/share/gameplan/state.db",
    )
    state_restore_p.add_argument(
        "--yes", action="store_true",
        help="skip the interactive confirmation prompt",
    )
    state_restore_p.set_defaults(handler=cmd_state_restore)

    # #163: secrets wire/check (CLI mirror of v2 GUI's `wireSecrets`/
    # `checkSecrets` Tauri commands at v2/src-tauri/src/commands.rs).
    secrets_p = sub.add_parser(
        "secrets",
        help="manage the operator's secrets symlink (#163). "
             "`wire <path>` creates ~/.gameplan/.env.secrets as a symlink "
             "to <path>; `check` reports whether it is currently wired.",
    )
    secrets_sub = secrets_p.add_subparsers(dest="secrets_cmd", required=True)

    secrets_wire_p = secrets_sub.add_parser(
        "wire",
        help="create ~/.gameplan/.env.secrets as a symlink to <path>. "
             "Refuses to overwrite an existing symlink unless --force.",
    )
    secrets_wire_p.add_argument(
        "path", help="absolute path to an existing readable secrets file",
    )
    secrets_wire_p.add_argument(
        "--force", action="store_true",
        help="replace an existing symlink at ~/.gameplan/.env.secrets",
    )
    secrets_wire_p.set_defaults(handler=cmd_secrets_wire)

    secrets_check_p = secrets_sub.add_parser(
        "check",
        help="print whether secrets are wired (exit 0 wired, 1 not).",
    )
    secrets_check_p.set_defaults(handler=cmd_secrets_check)

    # #153: one-shot self-diagnostic. Reads-only checks across
    # secrets, DB, plans/profiles dirs, locks. Returns 0 if all
    # green or yellow, 1 if any red.
    doctor_p = sub.add_parser(
        "doctor",
        help="one-shot self-diagnostic (#153). Prints green/yellow/red "
             "summary across secrets, DB, plans/profiles dirs, locks, "
             "schema migrations.",
    )
    doctor_p.add_argument("--db", default=None, help="override the SQLite DB path")
    doctor_p.add_argument("--plans-dir", default=None, help="override plans directory")
    doctor_p.add_argument("--profiles-dir", default=None, help="override profiles directory")
    doctor_p.add_argument("--locks-dir", default=None, help="override locks directory")
    doctor_p.set_defaults(handler=cmd_doctor)

    # gameplan run
    run_p = sub.add_parser("run", help="execute a gameplan end-to-end")
    run_p.add_argument("plan", help="gameplan name to execute")
    run_p.add_argument("--project", required=True, help="owner/repo (e.g. example/project)")
    run_p.add_argument("--ticket", type=int, required=True, help="issue number to fix")
    run_p.add_argument("--plans-dir", type=Path, default=Path("~/.gameplan/plans").expanduser())
    run_p.add_argument("--profiles-dir", type=Path, default=Path("~/.gameplan/profiles").expanduser())
    run_p.add_argument("--project-dir", type=Path, default=None,
                       help="local git checkout for the project. Default: search "
                            "~/<repo>, ~/<repo>_repo, ~/dev/<repo> "
                            "in order; first existing directory wins.")
    run_p.add_argument("--keep-worktree", action="store_true",
                       help="do not remove the run's worktree on exit (pilot/debug inspection)")
    run_p.add_argument("--db", type=str, default=None, help="override SQLite DB path")
    run_p.add_argument("--on-lock", choices=["fail", "wait", "steal"], default="fail",
                       help="behavior when a live holder has the lock (default: fail)")
    run_p.add_argument("--lock-poll-interval", type=float, default=5.0,
                       help="seconds between polls when --on-lock=wait (default: 5)")
    run_p.add_argument("--lock-wait-deadline", type=float, default=3600.0,
                       help="max seconds to wait when --on-lock=wait (default: 3600)")
    run_p.add_argument("--locks-dir", type=Path, default=None,
                       help="override lockfile directory (default: ~/.gameplan/locks)")
    run_p.add_argument("--allow-budget-overrun", action="store_true",
                       help="do not halt on budget_usd exceedance (#93). "
                            "Use when an operator has accepted the cost.")
    # #147: hard run-wide cap. Independent of per-profile budget_usd
    # (#93). Halts the run as soon as cumulative spend crosses the
    # threshold; status=budget_exceeded.
    run_p.add_argument("--max-cost", type=float, default=None, metavar="USD",
                       help="hard cap on total run spend. Halts the run as "
                            "soon as cumulative cost exceeds this value "
                            "(status=budget_exceeded). Independent of "
                            "per-profile budget_usd (#93).")
    # #171: --detach spawns a daemonized subprocess and returns
    # immediately. The daemon runs the plan to completion and writes
    # its run_id + final status to a JSON status file. Used by
    # do_dispatch_batch to fan out work across many tickets in
    # parallel without blocking the orchestrating step.
    run_p.add_argument("--detach", action="store_true",
                       help="spawn a daemonized subprocess and return "
                            "immediately. The daemon writes its run_id + "
                            "final status to --detach-status-file. "
                            "Used by do_dispatch_batch for parallel fan-out.")
    run_p.add_argument("--detach-status-file", type=Path, default=None,
                       help="JSON status file path for --detach mode. "
                            "Default: ~/.local/share/gameplan/detached/<run_id>.json. "
                            "Parent dir is created automatically.")
    run_p.add_argument("--detach-daemon", action="store_true",
                       help=argparse.SUPPRESS)  # internal: marks the daemon process
    run_p.add_argument("--dry-run", action="store_true",
                       help="render prompts and per-step costs without "
                            "invoking hermes. Skips lock, DB, worktree. "
                            "Useful when authoring a new workflow. (#101)")
    run_p.add_argument("--json", action="store_true",
                       help="emit --dry-run output as JSON. Machine-readable; "
                            "intended for the GUI preview modal. (#101)")
    run_p.add_argument("--only-step", default=None, metavar="STEP_ID",
                       help="run only this step (and any steps declared before it). "
                            "Stops after the named step; later steps are skipped. "
                            "For recovering from a failed run: read the suggested "
                            "command in `gameplan runs show <run-id>`. (#111)")
    # #148: resume a failed run. Drops already-succeeded steps and
    # seeds the runner's carry-forward from the persisted
    # step_results so the new run picks up where the old one left
    # off. Mutually exclusive with --only-step? No — they compose:
    # resume first, then truncate.
    run_p.add_argument("--continue-from", default=None, metavar="RUN_ID",
                       help="resume a failed run. Drops the steps that already "
                            "succeeded and starts at the first failed step, "
                            "seeding carry-forward from the prior run's "
                            "step_results. The new run gets a fresh run_id; "
                            "the original failed row is preserved. (#148)")
    run_p.set_defaults(handler=cmd_run)

    # gameplan run-batch (#105)
    batch_p = sub.add_parser("run-batch",
                              help="sequentially dispatch tickets through a plan (#105)")
    batch_p.add_argument("plan", help="gameplan name to execute")
    batch_p.add_argument("--project", required=True, help="owner/repo (e.g. example/project)")
    batch_p.add_argument("--tickets", required=True,
                          help="comma-separated ticket numbers or ranges (e.g. 1,2,3 or 1-5)")
    batch_p.add_argument("--plans-dir", type=Path, default=Path("~/.gameplan/plans").expanduser())
    batch_p.add_argument("--profiles-dir", type=Path, default=Path("~/.gameplan/profiles").expanduser())
    batch_p.add_argument("--project-dir", type=Path, default=None,
                          help="local git checkout for the project")
    batch_p.add_argument("--db", type=str, default=None, help="override SQLite DB path")
    batch_p.add_argument("--on-lock", choices=["fail", "wait", "steal"], default="fail",
                          help="behavior when another run holds the lock (default: fail)")
    batch_p.add_argument("--lock-poll-interval", type=float, default=5.0)
    batch_p.add_argument("--lock-wait-deadline", type=float, default=3600.0)
    batch_p.add_argument("--locks-dir", type=Path, default=None)
    batch_p.add_argument("--allow-budget-overrun", action="store_true")
    batch_p.add_argument("--keep-worktree", action="store_true")
    batch_p.add_argument("--stop-on-failure", action="store_true",
                          help="halt the batch after the first non-completed ticket (#105)")
    batch_p.add_argument("--phase-gate", action="store_true",
                          help="honor `phase:N` labels on issues; run phase 0 before phase 1 (#105)")
    batch_p.add_argument("--continue-from", dest="continue_from", default=None,
                          help="batch identity; skip tickets whose (project, ticket) is already terminal")
    batch_p.add_argument("--json", action="store_true",
                          help="emit batch summary as JSON")
    batch_p.set_defaults(handler=cmd_run_batch)

    # gameplan profile
    profile_p = sub.add_parser("profile", help="profile management")
    profile_sub = profile_p.add_subparsers(dest="profile_cmd", required=False)
    profile_list_p = profile_sub.add_parser("list", help="list profiles")
    profile_list_p.add_argument("--profiles-dir", type=Path, default=Path("~/.gameplan/profiles").expanduser())
    profile_list_p.set_defaults(handler=cmd_profile_list)
    profile_show_p = profile_sub.add_parser("show", help="show profile details")
    profile_show_p.add_argument("name", help="profile name")
    profile_show_p.add_argument("--profiles-dir", type=Path, default=Path("~/.gameplan/profiles").expanduser())
    profile_show_p.set_defaults(handler=cmd_profile_show)

    profile_new_p = profile_sub.add_parser("new", help="scaffold a new profile (#102)")
    profile_new_p.add_argument("name", help="profile name (filename without .yaml)")
    profile_new_p.add_argument("--profiles-dir", type=Path, default=Path("~/.gameplan/profiles").expanduser())
    profile_new_p.add_argument("--from", dest="from_existing", default=None,
                                help="copy an existing profile as the starting point")
    profile_new_p.add_argument("--provider", default=None,
                                help="model.provider (default: ~/.hermes/config.yaml)")
    profile_new_p.add_argument("--model-id", dest="model_id", default=None,
                                help="model.id (default: ~/.hermes/config.yaml)")
    profile_new_p.add_argument("--force", action="store_true",
                                help="overwrite if the profile already exists")
    profile_new_p.set_defaults(handler=cmd_profile_new)

    profile_edit_p = profile_sub.add_parser("edit", help="open profile in $EDITOR (#102)")
    profile_edit_p.add_argument("name", help="profile name")
    profile_edit_p.add_argument("--profiles-dir", type=Path, default=Path("~/.gameplan/profiles").expanduser())
    profile_edit_p.set_defaults(handler=cmd_profile_edit)

    # gameplan import-agents
    import_p = sub.add_parser(
        "import-agents",
        help="borrow crewai-pipeline agents.yaml agents as gameplan profiles",
    )
    import_p.add_argument("agents_yaml", help="path to the crewai-pipeline config/agents.yaml")
    import_p.add_argument("--project", required=True, help="project key in agents.yaml (e.g. project)")
    import_p.add_argument("--roles", action="store_true",
                          help="also import role agents as skeletal profiles (their prompts live in flow code)")
    import_p.add_argument("--shared", action="store_true",
                          help="drop the <project>- name prefix (specialist prompts are identical across projects)")
    import_p.add_argument("--dry-run", action="store_true", help="print what would be written")
    import_p.add_argument("--force", action="store_true", help="overwrite existing profiles")
    import_p.add_argument("--profiles-dir", type=Path, default=Path("~/.gameplan/profiles").expanduser())
    import_p.set_defaults(handler=cmd_import_agents)

    # gameplan plan
    plan_p = sub.add_parser("plan", help="gameplan management")
    plan_sub = plan_p.add_subparsers(dest="plan_cmd", required=False)
    plan_list_p = plan_sub.add_parser("list", help="list plans")
    plan_list_p.add_argument("--plans-dir", type=Path, default=Path("~/.gameplan/plans").expanduser())
    plan_list_p.set_defaults(handler=cmd_plan_list)
    plan_show_p = plan_sub.add_parser("show", help="show plan YAML")
    plan_show_p.add_argument("name", help="plan name")
    plan_show_p.add_argument("--plans-dir", type=Path, default=Path("~/.gameplan/plans").expanduser())
    plan_show_p.set_defaults(handler=cmd_plan_show)
    plan_validate_p = plan_sub.add_parser("validate", help="validate plan against registry")
    plan_validate_p.add_argument("name", help="plan name")
    plan_validate_p.add_argument("--plans-dir", type=Path, default=Path("~/.gameplan/plans").expanduser())
    plan_validate_p.add_argument("--profiles-dir", type=Path, default=Path("~/.gameplan/profiles").expanduser())
    plan_validate_p.set_defaults(handler=cmd_plan_validate)

    plan_new_p = plan_sub.add_parser("new", help="scaffold a new plan (#102)")
    plan_new_p.add_argument("name", help="plan name (filename without .yaml)")
    plan_new_p.add_argument("--plans-dir", type=Path, default=Path("~/.gameplan/plans").expanduser())
    plan_new_p.add_argument("--force", action="store_true",
                             help="overwrite if the plan already exists")
    plan_new_p.set_defaults(handler=cmd_plan_new)

    plan_edit_p = plan_sub.add_parser("edit", help="open plan in $EDITOR (#102)")
    plan_edit_p.add_argument("name", help="plan name")
    plan_edit_p.add_argument("--plans-dir", type=Path, default=Path("~/.gameplan/plans").expanduser())
    plan_edit_p.set_defaults(handler=cmd_plan_edit)

    plan_examples_p = plan_sub.add_parser(
        "examples", help="list the example pipelines shipped with the wheel"
    )
    plan_examples_p.add_argument(
        "--copy-to", type=Path, default=None,
        help="directory to copy the example YAMLs into (default: ~/.gameplan/plans/)",
    )
    plan_examples_p.add_argument(
        "--force", action="store_true",
        help="overwrite existing files in --copy-to",
    )
    plan_examples_p.set_defaults(handler=cmd_plan_examples)

    # gameplan step
    step_p = sub.add_parser("step", help="step registry")
    step_sub = step_p.add_subparsers(dest="step_cmd", required=False)
    step_list_p = step_sub.add_parser("list", help="list registered step types")
    step_list_p.add_argument("--json", action="store_true", help="emit JSON")
    step_list_p.set_defaults(handler=cmd_step_list)

    step_info_p = step_sub.add_parser("info", help="show one step's contract (#103)")
    step_info_p.add_argument("name", help="step name (run `gameplan step list` for available steps)")
    step_info_p.add_argument("--json", action="store_true", help="emit JSON")
    step_info_p.set_defaults(handler=cmd_step_info)

    # gameplan runs
    runs_p = sub.add_parser("runs", help="run history")
    runs_sub = runs_p.add_subparsers(dest="runs_cmd", required=False)
    runs_list_p = runs_sub.add_parser("list", help="list recent runs")
    runs_list_p.add_argument("--limit", type=int, default=50)
    runs_list_p.add_argument("--failure-only", action="store_true",
                              help="only show failed/needs_human runs (#104)")
    runs_list_p.set_defaults(handler=cmd_runs_list)

    runs_show_p = runs_sub.add_parser("show", help="show one run's trajectory (#104)")
    runs_show_p.add_argument("run_id", help="run id (8-char hex)")
    runs_show_p.add_argument("--json", action="store_true", help="emit JSON")
    runs_show_p.set_defaults(handler=cmd_runs_show)

    # #155: retention. Cron-friendly: `0 3 * * 0 gameplan runs prune --older-than 30d`.
    def _non_negative_int(value: str) -> int:
        n = int(value)
        if n < 0:
            raise argparse.ArgumentTypeError(
                f"must be a non-negative integer, got {value!r}"
            )
        return n

    runs_prune_p = runs_sub.add_parser(
        "prune", help="delete old runs to bound DB size (#155)",
    )
    runs_prune_p.add_argument(
        "--older-than", type=_non_negative_int, default=30, metavar="DAYS",
        help="delete runs older than N days (default: 30, must be >= 0)",
    )
    runs_prune_p.add_argument(
        "--keep-failure", type=_non_negative_int, default=5, metavar="N",
        help="preserve the N most recent non-completed runs (default: 5, must be >= 0)",
    )
    runs_prune_p.add_argument(
        "--dry-run", action="store_true",
        help="print what would be deleted without modifying the DB",
    )
    runs_prune_p.add_argument(
        "--vacuum", action="store_true",
        help="run VACUUM after deletion to reclaim disk space",
    )
    runs_prune_p.add_argument("--db", default=None, help="override the SQLite DB path")
    runs_prune_p.set_defaults(handler=cmd_runs_prune)

    # gameplan locks
    locks_p = sub.add_parser("locks", help="lock management")
    locks_sub = locks_p.add_subparsers(dest="locks_cmd", required=False)
    locks_list_p = locks_sub.add_parser("list", help="list active locks")
    locks_list_p.add_argument("--stale", action="store_true", help="only show stale locks (>1h old or held by a dead PID)")
    locks_list_p.set_defaults(handler=cmd_locks_list)
    locks_clean_p = locks_sub.add_parser("clean", help="clean stale locks")
    locks_clean_p.set_defaults(handler=cmd_locks_clean)

    locks_acquire_p = locks_sub.add_parser("acquire", help="acquire a lock")
    locks_acquire_p.add_argument("--project", required=True, help="project slug (e.g. example/project)")
    locks_acquire_p.add_argument("--ticket", required=True, type=int, help="ticket id")
    locks_acquire_p.add_argument("--steal", action="store_true", help="overwrite any existing lockfile entry (live or stale)")
    locks_acquire_p.add_argument("--locks-dir", default=None, help="override locks directory (default: ~/.gameplan/locks)")
    locks_acquire_p.set_defaults(handler=cmd_locks_acquire)

    locks_release_p = locks_sub.add_parser("release", help="release a lockfile by path")
    locks_release_p.add_argument("path", help="lockfile path to release")
    locks_release_p.add_argument("--force", action="store_true", help="release even if the recorded PID is not ours")
    locks_release_p.set_defaults(handler=cmd_locks_release)

    # #136: live-tail a running run.
    watch_p = sub.add_parser(
        "watch",
        help="live-tail a run (status, cost, step progress)",
    )
    watch_p.add_argument("run_id", help="run_id to watch (e.g. spawned:owner/repo:123)")
    watch_p.add_argument(
        "--interval",
        type=float,
        default=1.0,
        help="poll interval in seconds (default: 1.0, min: 0.2)",
    )
    watch_p.add_argument(
        "--once",
        action="store_true",
        help="take a single snapshot and exit (don't loop)",
    )
    watch_p.add_argument(
        "--db",
        default=None,
        help="override the SQLite DB path (default: GAMEPLAN_DB env or ~/.local/share/gameplan/state.db)",
    )
    watch_p.set_defaults(handler=cmd_watch)

    locks_show_p = locks_sub.add_parser("show", help="show lockfile holder info")
    locks_show_p.add_argument("path", help="lockfile path to show")
    locks_show_p.set_defaults(handler=cmd_locks_show)

    # gameplan cost
    cost_p = sub.add_parser("cost", help="cost ledger")
    cost_p.add_argument("ticket", nargs="?", type=int, default=None, help="ticket id (optional, back-compat)")
    cost_p.add_argument("--month", default=None, help="filter to YYYY-MM (default: current month)")
    cost_p.add_argument("--by", choices=["profile", "ticket"], default="profile",
                       help="group rollup by profile (default) or ticket")
    cost_p.add_argument("--db", type=str, default=None, help="override SQLite DB path")
    # #93: --budget <run-id> flag replaces what would otherwise be a
    # `cost budget` subcommand. Why a flag, not a subcommand: argparse
    # tries to match a subparser choice before the positional <ticket>,
    # which broke the legacy `gameplan cost <ticket>` shape that
    # operators depend on (regression caught by test_cli.py
    # ::test_cost_with_ticket). A `--budget` flag preserves both shapes
    # cleanly: `gameplan cost 573` (legacy) and `gameplan cost
    # --budget <run-id>` (new) parse without ambiguity.
    cost_p.add_argument("--budget", dest="budget_run_id", default=None, metavar="RUN_ID",
                       help="show per-profile budget cap vs spent for a run (#93)")
    cost_p.add_argument(
        "--profiles-dir", type=Path,
        default=Path("~/.gameplan/profiles").expanduser(),
        help="(only used with --budget) profiles directory to read caps from",
    )
    cost_p.set_defaults(handler=cmd_cost)

    # gameplan openspec — wrapper around the vendored @fission-ai/openspec CLI.
    # Mirrors the Tauri commands at v2/src-tauri/src/openspec.rs. The
    # vendored bin is the single source of truth; this is just a thin
    # CLI surface so operators can drive openspec from scripts and Make
    # recipes without launching the v2 GUI.
    _add_openspec_subparser(sub)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return 0
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())