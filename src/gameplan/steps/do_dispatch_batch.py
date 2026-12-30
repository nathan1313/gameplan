"""DoDispatchBatchStep — fan out a sub-plan across many tickets in parallel.

Spawns one `gameplan run --detach` subprocess per (project, ticket)
pair, then polls their status files until all complete (or the
dispatch_timeout_seconds elapses). Outcomes are aggregated into a
single summary the orchestrating plan can route on.

State keys read:
  - state.batch_tickets      list[(owner_repo, ticket_id)] REQUIRED.
                            The tickets to dispatch. Tuples are
                            (owner_repo_str, ticket_id_int).
  - state.dispatch_plan      str.  REQUIRED. The sub-plan name to
                                    run against each ticket (loaded
                                    from the same --plans-dir).
  - state.dispatch_plans_dir Path.  Optional. Default: same dir as
                                       the orchestrating plan.
  - state.dispatch_profiles_dir Path.  Optional. Same default.
  - state.dispatch_project_dir  Path.  Optional. Default: searched
                                          via the same heuristic
                                          as `gameplan run`.
  - state.dispatch_db        str.  Optional. Override SQLite DB path
                                       (default: GAMEPLAN_DB env or
                                       operator\'s state.db).
  - state.dispatch_timeout_seconds  float.  Optional. Default 1800
                                                  (30 min). Total
                                                  wall-clock budget.
  - state.dispatch_poll_interval_seconds float.  Optional. Default 5.
  - state.dispatch_status_dir  Path.  Optional. Default
                                       ~/.local/share/gameplan/detached/.
                                       Each sub-run writes its own
                                       status file under this dir.
  - state.dispatch_extra_args  list[str].  Optional. Extra args passed
                                             to every detached sub-run
                                             (e.g. ["--max-cost", "0.50"]).
  - state.dispatch_halt_treatment  str.  Optional. How to classify
                                              child runs whose final
                                              status is "needs_human"
                                              (i.e. do_halt was the
                                              last step). One of:
                                              "failure" (default —
                                              batch is marked failed
                                              if any child halted;
                                              backwards compatible),
                                              "success" (halts count
                                              as success), or
                                              "infra-failure" (halts
                                              count as infra failure,
                                              suggesting retry the
                                              whole batch).
                                              Children that end in
                                              "failed", "infra-failure",
                                              or any other non-target
                                              status always count
                                              according to the existing
                                              aggregation rules; this
                                              key ONLY affects the
                                              "needs_human" case.

State keys written:
  - state.dispatch_results   list[dict].  Per-ticket outcomes:
                                         [{"ticket_id": int,
                                           "run_id": str,
                                           "status": str,  # started|completed|failed|infra-failure|timeout
                                           "elapsed_seconds": float,
                                           "error": str}, ...]
  - state.dispatch_run_ids   list[str].  Just the run_ids, ordered
                                          to match state.batch_tickets.

Outcomes:
  - "success": all sub-runs reached "completed".
  - "failure": at least one sub-run ended in "failed" (or had
               outcome=failure); others may be fine. The plan
               author can route failure however they like.
  - "infra-failure": a sub-run\'s status file went missing or
                     unreadable, OR the dispatcher itself
                     crashed, OR the timeout was hit while
                     sub-runs were still running.

Examples in plan YAML:

    - id: fan_out
      step: do_dispatch_batch
      profiles: []
      # Operator seeds state.batch_tickets at run-seed time via a
      # preceding fetch step that populates a list of issue numbers.

    - id: triage_each
      step: do_dispatch_batch
      profiles: []
      # Dispatch the same triage plan across 10 incoming bugs in
      # parallel; aggregate the results downstream.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from gameplan.step import Step, StepResult, step


def _default_dispatch_status_dir() -> "Path":
    return Path("~/.local/share/gameplan/detached").expanduser()


@step
class DoDispatchBatchStep(Step):
    """Fan out a sub-plan across many tickets in parallel."""

    EXPECTED_OUTCOMES: tuple[str, ...] = ("success", "failure", "infra-failure")

    name = "do_dispatch_batch"

    def run(self, state: dict[str, Any], profiles: list[Any]) -> StepResult:
        del profiles  # unused; orchestration step, not an LLM call

        # ---- 1. Validate inputs ----
        batch_tickets = state.get("batch_tickets")
        if not batch_tickets or not isinstance(batch_tickets, list):
            return StepResult.failure(
                summary="dispatch_batch aborted: state.batch_tickets must be a non-empty list of (owner_repo, ticket_id) tuples",
            )
        for i, entry in enumerate(batch_tickets):
            if not isinstance(entry, (list, tuple)) or len(entry) != 2:
                return StepResult.failure(
                    summary=f"dispatch_batch aborted: batch_tickets[{i}] is not a (owner_repo, ticket_id) tuple (got {entry!r})",
                )
            owner_repo, ticket_id = entry
            if not isinstance(owner_repo, str) or "/" not in owner_repo:
                return StepResult.failure(
                    summary=f"dispatch_batch aborted: batch_tickets[{i}][0] must be owner/repo (got {owner_repo!r})",
                )
            if not isinstance(ticket_id, int):
                return StepResult.failure(
                    summary=f"dispatch_batch aborted: batch_tickets[{i}][1] must be an int ticket id (got {ticket_id!r})",
                )

        dispatch_plan = state.get("dispatch_plan")
        if not dispatch_plan or not isinstance(dispatch_plan, str):
            return StepResult.failure(
                summary="dispatch_batch aborted: state.dispatch_plan must be set to a sub-plan name",
            )

        plans_dir = state.get("dispatch_plans_dir") or state.get("plans_dir")
        if plans_dir is not None:
            plans_dir = Path(plans_dir).expanduser()
        profiles_dir = state.get("dispatch_profiles_dir") or state.get("profiles_dir")
        if profiles_dir is not None:
            profiles_dir = Path(profiles_dir).expanduser()
        project_dir = state.get("dispatch_project_dir")
        if project_dir is not None:
            project_dir = Path(project_dir).expanduser()
        db_override = state.get("dispatch_db")
        timeout_seconds = float(state.get("dispatch_timeout_seconds", 1800))
        poll_interval = float(state.get("dispatch_poll_interval_seconds", 5))
        halt_treatment = state.get("dispatch_halt_treatment", "failure")
        if halt_treatment not in ("failure", "success", "infra-failure"):
            return StepResult.failure(
                summary=f"dispatch_batch aborted: dispatch_halt_treatment must be 'failure', 'success', or 'infra-failure', got {halt_treatment!r}",
            )
        status_dir = Path(
            state.get("dispatch_status_dir") or _default_dispatch_status_dir()
        ).expanduser()
        extra_args = state.get("dispatch_extra_args") or []
        if not isinstance(extra_args, list):
            return StepResult.failure(
                summary=f"dispatch_batch aborted: state.dispatch_extra_args must be a list, got {type(extra_args).__name__}",
            )
        status_dir.mkdir(parents=True, exist_ok=True)

        # ---- 2. Spawn one detached subprocess per ticket ----
        spawned: list[dict[str, Any]] = []
        for owner_repo, ticket_id in batch_tickets:
            # Status file per ticket — unique, deterministic.
            run_id_seed = f"{owner_repo.replace('/', '_')}__{ticket_id}__{int(time.time()*1e6)}"
            status_path = status_dir / f"{run_id_seed}.json"

            argv = [
                sys.executable, "-m", "gameplan.cli", "run", dispatch_plan,
                "--project", owner_repo,
                "--ticket", str(ticket_id),
                "--detach",
                "--detach-status-file", str(status_path),
            ]
            if plans_dir is not None:
                argv += ["--plans-dir", str(plans_dir)]
            if profiles_dir is not None:
                argv += ["--profiles-dir", str(profiles_dir)]
            if project_dir is not None:
                argv += ["--project-dir", str(project_dir)]
            if db_override is not None:
                argv += ["--db", str(db_override)]
            argv += list(extra_args)

            try:
                proc = subprocess.Popen(
                    argv,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    start_new_session=False,
                )
            except OSError as e:
                # Infra-failure: at least one ticket\'s daemon
                # failed to spawn. Mark this ticket as infra-failure
                # and continue trying the others — a single
                # permission glitch shouldn\'t poison the rest.
                spawned.append({
                    "ticket_id": ticket_id,
                    "owner_repo": owner_repo,
                    "run_id": "",
                    "status_path": str(status_path),
                    "pid": 0,
                    "spawn_error": f"{type(e).__name__}: {e}",
                    "started_at": datetime.now(timezone.utc).isoformat(),
                })
                continue

            spawned.append({
                "ticket_id": ticket_id,
                "owner_repo": owner_repo,
                "run_id": "",
                "status_path": str(status_path),
                "pid": proc.pid,
                "spawn_error": "",
                "started_at": datetime.now(timezone.utc).isoformat(),
            })

        # ---- 3. Poll status files until all complete or timeout ----
        deadline = time.monotonic() + timeout_seconds
        while True:
            all_done = True
            any_missing = False
            for entry in spawned:
                if entry["spawn_error"]:
                    # Already failed at spawn; skip.
                    continue
                if entry["run_id"] and entry.get("final_status"):
                    # Already have final outcome recorded.
                    continue
                status_path = Path(entry["status_path"])
                if not status_path.exists():
                    any_missing = True
                    all_done = False
                    continue
                try:
                    data = json.loads(status_path.read_text())
                except (json.JSONDecodeError, OSError):
                    all_done = False
                    continue
                status = data.get("status", "")
                if status == "starting":
                    # Still booting.
                    all_done = False
                    continue
                # Daemon has a final outcome (or at least a run_id).
                entry["run_id"] = data.get("run_id") or entry["run_id"]
                entry["final_status"] = status
                entry["error"] = data.get("error", "")
                entry["ended_at"] = data.get("ended_at", "")
                entry["daemon_started_at"] = data.get("started_at", "")
            if all_done:
                break
            if time.monotonic() >= deadline:
                # Timeout. Mark any not-yet-done entries as "timeout".
                for entry in spawned:
                    if entry.get("spawn_error"):
                        continue
                    if not entry.get("final_status"):
                        entry["final_status"] = "timeout"
                        entry["error"] = f"timed out after {timeout_seconds}s"
                break
            time.sleep(poll_interval)

        # ---- 4. Aggregate outcomes ----
        results = []
        run_ids = []
        any_failure = False
        any_infra_failure = False
        for entry in spawned:
            if entry["spawn_error"]:
                results.append({
                    "ticket_id": entry["ticket_id"],
                    "owner_repo": entry["owner_repo"],
                    "run_id": "",
                    "status": "infra-failure",
                    "elapsed_seconds": 0.0,
                    "error": entry["spawn_error"],
                })
                run_ids.append("")
                any_infra_failure = True
                continue
            # Prefer the daemon's own started_at from the status
            # file. Falls back to our spawn-time tracker if the
            # daemon didn't write one (e.g. legacy daemon or
            # partial-write recovery).
            started_at = entry.get("daemon_started_at") or entry.get("started_at", "")
            ended_at = entry.get("ended_at", "")
            elapsed = 0.0
            try:
                if started_at and ended_at:
                    elapsed = (
                        datetime.fromisoformat(ended_at)
                        - datetime.fromisoformat(started_at)
                    ).total_seconds()
            except Exception:
                pass
            final_status = entry.get("final_status", "timeout")
            results.append({
                "ticket_id": entry["ticket_id"],
                "owner_repo": entry["owner_repo"],
                "run_id": entry.get("run_id", ""),
                "status": final_status,
                "elapsed_seconds": elapsed,
                "error": entry.get("error", ""),
            })
            run_ids.append(entry.get("run_id", ""))
            if final_status == "completed":
                pass
            elif final_status == "failed":
                any_failure = True
            else:
                # infra-failure, timeout, or anything else not "completed"
                any_infra_failure = True

        # ---- 5. Return aggregated StepResult ----
        # First, classify each child status into the three buckets.
        # Halt treatment is configurable so plans where do_halt is
        # an intentional terminator (e.g. operator triage) don't
        # fail the whole batch.
        any_failure = False
        any_infra_failure = False
        n_completed = 0
        n_failed = 0
        n_halted = 0
        n_infra = 0
        for r in results:
            s = r["status"]
            if s == "completed":
                n_completed += 1
            elif s == "needs_human":
                n_halted += 1
                if halt_treatment == "failure":
                    any_failure = True
                elif halt_treatment == "infra-failure":
                    any_infra_failure = True
                # halt_treatment == "success" → no failure marked
            elif s == "failed":
                n_failed += 1
                any_failure = True
            else:
                # timeout, infra-failure, or anything else
                n_infra += 1
                any_infra_failure = True

        # All completed → success.
        # Any infra-failure or timeout → infra-failure.
        # Any failed (or halted-as-failure) → failure.
        if any_infra_failure:
            outcome = "infra-failure"
        elif any_failure:
            outcome = "failure"
        else:
            outcome = "success"

        state["dispatch_results"] = results
        state["dispatch_run_ids"] = run_ids
        summary = (
            f"dispatch_batch: {n_completed} completed, "
            f"{n_halted} halted, {n_failed} failed, "
            f"{n_infra} infra-failure/timeout of {len(results)} ticket(s)"
        )
        if outcome == "infra-failure":
            return StepResult(
                outcome="infra-failure",
                data={"summary": summary, "dispatch_results": results},
            )
        if outcome == "failure":
            return StepResult.failure(
                summary=summary,
                dispatch_results=results,
            )
        return StepResult.success(
            summary=summary,
            dispatch_results=results,
        )
