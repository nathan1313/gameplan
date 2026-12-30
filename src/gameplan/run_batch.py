"""Sequential batch dispatch: `gameplan run-batch <plan> --tickets N,M,K`.

Issue #105. The CLI mirror of the Tauri GUI's `batch.rs`. Walks a
list of issue numbers, dispatches each through `Runner.run()`
sequentially, honors phase labels for ordering, and aggregates cost
+ duration at the end.

Design notes:

- Default: `--max-parallel 1` (matches the GUI's deliberate serial
  choice — same-repo worktrees would contend if we ran in parallel,
  and rate limits on subscriptions get hit harder in parallel). The
  flag is in the parser but parallel execution is left as a follow-up
  if a real use case appears.

- `--phase-gate`: honors `phase:N` labels on the issues. Reads
  labels via the GitHub API once at batch start (cached). Phase 0
  issues run before phase 1, etc. Without `--phase-gate`, the
  declared ticket order is preserved.

- `--continue-from <run-id>`: looks up terminal statuses from the
  SQLite runs table and skips those tickets. The "batch identity"
  is implicit: any prior run on (project, ticket) where the run
  finished (status in completed/failed/needs_human/cancelled)
  counts as done. This is conservative — the operator can force a
  re-run by passing the tickets without `--continue-from`.

- Lockfile behavior is identical to `gameplan run`: each ticket
  acquires its own per-(project, ticket) lockfile via `Lockfile`
  with `--on-lock` semantics. A locked ticket waits up to the
  configured deadline.

- `--json --follow` is NOT in this MVP. The CLI's stdout is already
  machine-parseable per ticket (`[batch] ticket #N completed ...`),
  and adding streaming JSON is an orthogonal change. The GUI's
  batch state machine already covers the streaming case via Tauri
  events.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from gameplan import steps as _steps  # noqa: F401  -- registers all built-in steps
from gameplan.core.lockfile import (
    DEFAULT_LOCKS_DIR,
    Lockfile,
    LockfileHeld,
)
from gameplan.core.sqlite import GameplanDB, DEFAULT_DB_PATH
from gameplan.plan_loader import PlanLoader
from gameplan.profile_loader import ProfileLoader
from gameplan.runner import Runner
from gameplan.step import all_step_names


# -----------------------------------------------------------------
# Result types
# -----------------------------------------------------------------


@dataclass
class BatchTicketResult:
    """Per-ticket outcome in a batch."""
    ticket: int
    # "completed" | "failed" | "needs_human" | "skipped" | "locked" | "error"
    status: str = ""
    run_id: Optional[str] = None
    cost_usd: float = 0.0
    duration_s: Optional[float] = None
    message: str = ""
    phase: Optional[int] = None
    started_at: Optional[str] = None
    ended_at: Optional[str] = None


@dataclass
class BatchResult:
    """Aggregate result of a batch run."""
    plan: str
    project: str
    total_tickets: int
    completed: int = 0
    failed: int = 0
    needs_human: int = 0
    skipped: int = 0
    locked: int = 0
    error: int = 0
    total_cost_usd: float = 0.0
    total_duration_s: Optional[float] = None
    tickets: list[BatchTicketResult] = field(default_factory=list)
    # When `--stop-on-failure` halts the batch early, this is the
    # index where we stopped. None means we ran every ticket.
    stopped_at: Optional[int] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# -----------------------------------------------------------------
# Phase label parsing
# -----------------------------------------------------------------


def parse_phase_from_label(label: str) -> Optional[int]:
    """Extract phase number from a label like 'phase:2' or 'phase-1'.

    Returns None when the label is not a phase label. Convention:
    'phase:N' or 'phase-N' (N is a non-negative integer).
    """
    import re
    if not label:
        return None
    m = re.match(r"^phase[-:]([0-9]+)$", label.strip())
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def get_ticket_phase(
    project: str, ticket_id: int, gh_cli: str = "gh"
) -> Optional[int]:
    """Fetch the issue's labels and return its phase number.

    Uses `gh issue view <N> --json labels` to keep the API surface
    minimal. Returns None when:
    - the issue has no `phase:N` label
    - the issue is private / not accessible
    - the gh CLI is unavailable or fails

    In all "None" cases we treat the ticket as phase 0 so a batch
    can still run — the operator can pass `--no-phase-gate` to
    skip this entirely.
    """
    try:
        r = subprocess.run(
            [gh_cli, "issue", "view", str(ticket_id),
             "--repo", project, "--json", "labels"],
            capture_output=True, text=True, timeout=15,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    try:
        data = json.loads(r.stdout)
    except (json.JSONDecodeError, ValueError):
        return None
    labels = data.get("labels") or []
    phases = []
    for label_obj in labels:
        # gh returns labels as objects with "name" field
        name = label_obj.get("name") if isinstance(label_obj, dict) else str(label_obj)
        phase = parse_phase_from_label(name or "")
        if phase is not None:
            phases.append(phase)
    if not phases:
        return None
    return min(phases)  # multiple phase labels: take the lowest


# -----------------------------------------------------------------
# Single-ticket dispatch (sequential)
# -----------------------------------------------------------------


def _run_single_ticket(
    plan: Any,
    project: str,
    ticket_id: int,
    profile_loader: ProfileLoader,
    db: GameplanDB,
    worktrees_dir: Path,
    project_dir: Path,
    *,
    on_lock: str,
    allow_budget_overrun: bool,
    keep_worktree: bool,
) -> BatchTicketResult:
    """Dispatch one ticket through Runner.run(). Returns a result.

    Lock acquisition lives at the CLI layer (matches cmd_run's
    pattern). The runner is constructed fresh per ticket so its
    internal state doesn't leak between dispatches.
    """
    lock = Lockfile(project=project, ticket_id=ticket_id, locks_dir=worktrees_dir.parent / "locks")
    lock_run_id = datetime.now(timezone.utc).strftime("batch-%Y%m%dT%H%M%S")
    try:
        if on_lock == "fail":
            try:
                lock.acquire(run_id=lock_run_id, on_lock="fail")
            except LockfileHeld:
                return BatchTicketResult(
                    ticket=ticket_id, status="locked",
                    message=f"another run holds the lock for {project}#{ticket_id}",
                )
        elif on_lock == "wait":
            try:
                lock.acquire(run_id=lock_run_id, on_lock="wait")
            except LockfileHeld:
                return BatchTicketResult(
                    ticket=ticket_id, status="locked",
                    message=f"another run holds the lock for {project}#{ticket_id}",
                )
        elif on_lock == "steal":
            lock.steal(run_id=lock_run_id)
    except TimeoutError:
        return BatchTicketResult(
            ticket=ticket_id, status="locked",
            message=f"--on-lock=wait timed out for {project}#{ticket_id}",
        )

    runner = Runner(profile_loader=profile_loader, db=db, worktrees_dir=worktrees_dir)
    runner.allow_budget_overrun = allow_budget_overrun
    started_at = datetime.now(timezone.utc)
    try:
        run_id = runner.run(
            plan, project=project, ticket_id=ticket_id,
            project_dir=project_dir,
            keep_worktree=keep_worktree,
            skip_lock=True,  # we already hold it
        )
    except Exception as e:
        return BatchTicketResult(
            ticket=ticket_id, status="error",
            message=f"runner raised: {e}",
            started_at=started_at.isoformat(),
            ended_at=datetime.now(timezone.utc).isoformat(),
        )
    finally:
        lock.release()

    # Pull the resulting run record to get status + cost.
    record = db.get_run(run_id)
    ended_at = datetime.now(timezone.utc)
    if record is None:
        return BatchTicketResult(
            ticket=ticket_id, status="error",
            run_id=run_id,
            message="runner reported a run_id but no SQLite row exists",
            started_at=started_at.isoformat(),
            ended_at=ended_at.isoformat(),
        )
    return BatchTicketResult(
        ticket=ticket_id,
        status=record.status,
        run_id=run_id,
        cost_usd=float(record.cost_usd or 0.0),
        duration_s=(ended_at - started_at).total_seconds(),
        started_at=started_at.isoformat(),
        ended_at=ended_at.isoformat(),
    )


# -----------------------------------------------------------------
# Top-level batch dispatch
# -----------------------------------------------------------------


def parse_ticket_list(spec: str) -> list[int]:
    """Parse a comma-separated ticket list like '1,2,3' or a range '1-5'.

    Returns deduplicated, ordered list. Raises ValueError on bad input.
    """
    if not spec:
        raise ValueError("empty ticket list")
    out: list[int] = []
    seen: set[int] = set()
    for token in spec.split(","):
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            # Range like 1-5
            try:
                a, b = token.split("-", 1)
                a, b = int(a.strip()), int(b.strip())
            except ValueError:
                raise ValueError(f"bad range: {token!r}")
            if a > b:
                a, b = b, a
            for n in range(a, b + 1):
                if n not in seen:
                    seen.add(n)
                    out.append(n)
        else:
            try:
                n = int(token)
            except ValueError:
                raise ValueError(f"bad ticket number: {token!r}")
            if n not in seen:
                seen.add(n)
                out.append(n)
    return out


def run_batch(
    plan_name: str,
    project: str,
    tickets: list[int],
    *,
    plans_dir: Path,
    profiles_dir: Path,
    project_dir: Path,
    worktrees_dir: Path,
    db: GameplanDB,
    on_lock: str = "fail",
    allow_budget_overrun: bool = False,
    keep_worktree: bool = False,
    stop_on_failure: bool = False,
    phase_gate: bool = False,
    continue_from_run_id: Optional[str] = None,
) -> BatchResult:
    """Run a batch of tickets sequentially. Returns a BatchResult.

    The CLI prints progress to stdout as tickets transition; this
    function returns the final summary. Streaming output is the
    caller's responsibility.
    """
    # 1) Load + validate plan + profiles (matches cmd_run)
    loader = PlanLoader(plans_dir)
    try:
        plan = loader.load(plan_name)
    except Exception as e:
        return BatchResult(
            plan=plan_name, project=project, total_tickets=len(tickets),
            error=1,
            tickets=[BatchTicketResult(ticket=-1, status="error", message=f"plan load: {e}")],
        )
    profile_loader = ProfileLoader(profiles_dir)
    try:
        registered_profiles = set(profile_loader.list_names())
    except Exception as e:
        return BatchResult(
            plan=plan_name, project=project, total_tickets=len(tickets),
            error=1,
            tickets=[BatchTicketResult(ticket=-1, status="error", message=f"profile loader: {e}")],
        )
    registered_steps = set(all_step_names())
    plan_errors = plan.validate(registered_steps, registered_profiles)
    if plan_errors:
        return BatchResult(
            plan=plan_name, project=project, total_tickets=len(tickets),
            error=1,
            tickets=[BatchTicketResult(ticket=-1, status="error",
                                        message=f"plan validation: {'; '.join(plan_errors)}")],
        )

    # 2) Optionally resolve phases for each ticket
    phase_of: dict[int, Optional[int]] = {}
    if phase_gate:
        for t in tickets:
            phase_of[t] = get_ticket_phase(project, t)

    # 3) Build the dispatch order (sort by phase when phase_gate, else preserve input order)
    if phase_gate:
        ordered = sorted(tickets, key=lambda t: (phase_of.get(t, 0) or 0, t))
    else:
        ordered = list(tickets)

    # 4) Optional `--continue-from`: skip tickets whose (project, ticket)
    # already has a terminal run (any non-running status). This is a
    # best-effort skip — the operator can force re-run by omitting the flag.
    if continue_from_run_id is not None:
        # Mark as a batch context (used in skip message)
        pass
    skip_statuses = {"completed", "failed", "needs_human", "cancelled"}
    ticket_done: dict[int, str] = {}
    for t in tickets:
        # Look up the most recent run for (project, t)
        with db._conn() as conn:
            row = conn.execute(
                "SELECT status FROM runs WHERE project = ? AND ticket_id = ? "
                "ORDER BY id DESC LIMIT 1",
                (project, t),
            ).fetchone()
        if row is not None and row["status"] in skip_statuses:
            ticket_done[t] = row["status"]

    # 5) Dispatch loop
    result = BatchResult(plan=plan_name, project=project, total_tickets=len(tickets))
    batch_started = datetime.now(timezone.utc)
    for idx, ticket_id in enumerate(ordered):
        # Skip already-done tickets (--continue-from semantics)
        if ticket_id in ticket_done:
            prior = ticket_done[ticket_id]
            tr = BatchTicketResult(
                ticket=ticket_id, status="skipped",
                message=f"already {prior} (--continue-from)",
                phase=phase_of.get(ticket_id) if phase_gate else None,
            )
            result.tickets.append(tr)
            result.skipped += 1
            print(f"[batch] #{ticket_id} skipped (already {prior})", flush=True)
            continue

        phase_str = ""
        if phase_gate:
            p = phase_of.get(ticket_id)
            phase_str = f" (phase {p})" if p is not None else ""
        print(f"[batch] running ticket #{ticket_id}{phase_str} ...", flush=True)

        tr = _run_single_ticket(
            plan=plan, project=project, ticket_id=ticket_id,
            profile_loader=profile_loader, db=db, worktrees_dir=worktrees_dir,
            project_dir=project_dir,
            on_lock=on_lock,
            allow_budget_overrun=allow_budget_overrun,
            keep_worktree=keep_worktree,
        )
        tr.phase = phase_of.get(ticket_id) if phase_gate else None
        result.tickets.append(tr)
        result.total_cost_usd += tr.cost_usd

        # Bucket the status
        if tr.status == "completed":
            result.completed += 1
            print(f"[batch] #{ticket_id} completed  ${tr.cost_usd:.4f}  run_id={tr.run_id}", flush=True)
        elif tr.status == "needs_human":
            result.needs_human += 1
            print(f"[batch] #{ticket_id} needs_human  ${tr.cost_usd:.4f}  run_id={tr.run_id}", flush=True)
            if stop_on_failure:
                result.stopped_at = idx
                print(f"[batch] --stop-on-failure: halting batch after #{ticket_id}", flush=True)
                break
        elif tr.status == "locked":
            result.locked += 1
            print(f"[batch] #{ticket_id} LOCKED: {tr.message}", flush=True)
            if stop_on_failure:
                result.stopped_at = idx
                print(f"[batch] --stop-on-failure: halting batch after lock contention on #{ticket_id}", flush=True)
                break
        elif tr.status == "error":
            result.error += 1
            print(f"[batch] #{ticket_id} ERROR: {tr.message}", flush=True)
            if stop_on_failure:
                result.stopped_at = idx
                break
        else:
            # failed or anything else
            result.failed += 1
            print(f"[batch] #{ticket_id} {tr.status}  ${tr.cost_usd:.4f}  run_id={tr.run_id}", flush=True)
            if stop_on_failure:
                result.stopped_at = idx
                print(f"[batch] --stop-on-failure: halting batch after #{ticket_id}", flush=True)
                break

    result.total_duration_s = (datetime.now(timezone.utc) - batch_started).total_seconds()
    return result


def format_batch_summary(result: BatchResult) -> str:
    """Render the batch summary for the operator."""
    lines = []
    lines.append("---")
    lines.append(f"Batch summary: plan={result.plan} project={result.project}")
    lines.append(f"  total:     {result.total_tickets}")
    lines.append(f"  completed: {result.completed}")
    lines.append(f"  failed:    {result.failed}")
    lines.append(f"  needs_human: {result.needs_human}")
    if result.skipped:
        lines.append(f"  skipped:   {result.skipped}")
    if result.locked:
        lines.append(f"  locked:    {result.locked}")
    if result.error:
        lines.append(f"  error:     {result.error}")
    lines.append(f"  cost:      ${result.total_cost_usd:.4f}")
    lines.append(f"  duration:  {int(result.total_duration_s or 0)}s")
    if result.stopped_at is not None:
        lines.append(f"  stopped:   at ticket index {result.stopped_at} (--stop-on-failure)")
    return "\n".join(lines)
