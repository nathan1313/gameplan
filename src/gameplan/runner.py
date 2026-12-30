"""Runner — the executor loop for gameplan runs.

The runner reads a Gameplan + a ticket ID + a project, and walks
the plan's steps sequentially. For each step it:
  1. Resolves profile names to Profile instances via ProfileLoader
  2. Applies the override map (state.overrides[step.id]) if any
  3. Instantiates the Step class and calls run(state, profiles)
  4. Merges StepResult.data into state.steps[step_id]
  5. Records step outcome in SQLite (run history)
  6. Honors retry_on / max_attempts for that step
  7. Honors needs_human to halt the run with status="needs_human"

Concurrent runs (multiple gameplan instances on the same machine):
- Worktree isolation (one worktree per run, auto-cleaned)
- Per-(project, ticket) lockfile (acquired before worktree create)
- SQLite WAL mode (multiple readers, one writer)
- GitHub PAT shared (with 429 retry; ticket #6)
"""

from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from gameplan.core.state import RunState
from gameplan.core.lockfile import Lockfile
from gameplan.core.worktree import Worktree
from gameplan.core.sqlite import GameplanDB
from gameplan.plan import Gameplan, Step
from gameplan.profile import Profile
from gameplan.profile_loader import ProfileLoader
from gameplan.step import Step as StepABC, StepResult, get_step_class
from gameplan.budget_enforcer import BudgetEnforcer, BudgetExceeded


log = logging.getLogger("gameplan.runner")


# Retry policy: when a step returns outcome="failure" AND the
# retry_on category matches a string in step.retry_on, the runner
# retries. Default behavior: failures are NOT retried unless the
# step explicitly opts in via retry_on.
RETRYABLE_FAILURE = ("infra_failure", "parse_miss")


@dataclass
class Runner:
    """The gameplan executor."""

    profile_loader: ProfileLoader
    db: GameplanDB
    worktrees_dir: Path
    # #93: when True, BudgetEnforcer is a no-op. CLI sets this from
    # --allow-budget-overrun so an operator who has weighed the cost
    # can deliberately run past a profile's budget_usd.
    allow_budget_overrun: bool = False

    def run(
        self,
        plan: Gameplan,
        project: str,
        ticket_id: int,
        project_dir: Path | None = None,
        keep_worktree: bool = False,
        worktree_base: str = "origin/main",
        on_lock: str = "wait",
        skip_lock: bool = False,
        # #147: hard cap on total run cost. Independent of per-profile
        # budgets (#93). When the running total exceeds this value the
        # runner halts with status="budget_exceeded". None = no cap.
        max_cost_usd: float | None = None,
        # #148: optional seed for `last_result_data` so a resumed run
        # starts with the prior step's carry-forward already in
        # state. Used by `gameplan run --continue-from <run-id>`.
        resume_seed: Optional[dict[str, Any]] = None,
    ) -> str:
        """Execute a gameplan. Returns the run_id.

        Lifecycle:
        1. Generate run_id
        2. Acquire lockfile (block / fail / skip per on_lock)
        3. Insert run record (status=running)
        4. Create worktree
        5. For each step in plan: instantiate, call run(), persist, retry-or-halt
        6. Update run status (completed / failed / needs_human)
        7. Clean up worktree (unless keep_worktree)
        8. Release lock

        project_dir: the local git checkout for the project. Required
        for the worktree to attach to. The CLI passes this explicitly
        (mapped from --project <owner/repo> to a local path) but
        callers can also use the parameter directly.
        """
        if project_dir is None:
            raise ValueError(
                "project_dir is required — pass an absolute local path "
                "to the git checkout for project {project!r}."
            )
        project_dir = Path(project_dir)

        run_id = uuid.uuid4().hex[:8]
        log.info("start run run_id=%s ticket=%s/%d", run_id, project, ticket_id)

        # cmd_run acquires the lock at the CLI layer (--on-lock flag
        # handling) and passes skip_lock=True; acquiring again here
        # would wait on our own process's lock until max_wait (run
        # 84ccf1d3 self-deadlocked 30 minutes on exactly this).
        # H10: track whether an unhandled exception escaped the inner
        # try — used to write a "failed" status so runs show doesn't
        # leave the row at "running" indefinitely after a crash.
        in_flight_exc: BaseException | None = None
        lock = Lockfile(project=project, ticket_id=ticket_id, locks_dir=self.worktrees_dir.parent / "locks")
        if not skip_lock:
            lock.acquire(run_id=run_id, on_lock=on_lock)

        state = RunState(
            run_id=run_id,
            project=project,
            ticket_id=ticket_id,
            started_at=datetime.now(timezone.utc),
        )
        # #147: remember the cap so the per-step check below can see it.
        self._max_cost_usd = max_cost_usd
        self.db.insert_run(
            run_id=run_id, ticket_id=ticket_id, project=project,
            status="running", started_at=state.started_at,
            plan_name=plan.name,
        )

        worktree = Worktree(
            path=self.worktrees_dir / run_id,
            project_dir=project_dir,
            ticket_id=ticket_id,
            run_id=run_id,
        )
        worktree.create(base=worktree_base)
        # Use the typed RunState field instead of stuffing into
        # state.steps (which is reserved for per-step RESULTS). This
        # survives Pydantic round-trips and is read by every step.
        state.worktree_path = str(worktree.path)
        state.project_dir = str(project_dir)
        # The orchestrator owns the branch name (issue #50 RC5), and
        # the worktree already creates it: iacp/autofix-<ticket>-<run6>.
        # expected_branch must be THE SAME ref — when they diverge the
        # coder gets contradictory instructions (template says "use
        # expected_branch", system prompt says "commit on the worktree's
        # branch") and may hallucinate a resolution instead of
        # committing (pilot run b9335d5a: coder reported 4 commits on a
        # branch that was 0 ahead; the validator correctly rejected).
        state.expected_branch = worktree.branch

        try:
            last_result_data: dict[str, Any] = {}
            # #148: when resuming, seed the carry-forward dict with
            # the persisted summaries of already-completed steps so
            # the first step of the resumed run sees the same
            # prior_result the failed run saw at the same point.
            if resume_seed:
                last_result_data.update(resume_seed)
            deferred_steps: list[Step] = []  # Bug #49: queue for end-of-run
            cancelled = False
            halted = False

            # Honor the plan's edge graph if present (v2 GUI writes
            # `edges`); fall back to declared order for linear plans.
            if plan.edges:
                # Dynamic DAG walk: after each step, only edges whose
                # condition matches the step's raw outcome activate
                # (None = always). A step with no matching edge ends
                # its branch; the run completes when every activated
                # branch has run. Each step executes at most once.
                adjacency: dict[str, list[Any]] = {}
                by_id = {s.id: s for s in plan.steps}
                indegree: dict[str, int] = {s.id: 0 for s in plan.steps}
                for e in plan.edges:
                    adjacency.setdefault(e.source, []).append(e)
                    # Cycle edges don't contribute to indegree for
                    # the initial ready-set seed — that would
                    # leave ready empty (every cycle node has
                    # indegree >= 1) and the loop would never
                    # start. They're still tracked in adjacency
                    # so they activate when the source fires.
                    if not e.cycle:
                        indegree[e.target] = indegree.get(e.target, 0) + 1
                # Initial ready-set: zero-indegree steps AND all
                # cycle steps (their cycle edges aren't counted
                # above so they start eligible for their first
                # visit). Cycle steps still observe the cap from
                # the cycle_visit_counts check at pop time.
                zero_indeg = [s for s in plan.steps if indegree.get(s.id, 0) == 0]
                cycle_steps = [s for s in plan.steps if s.cycle_max_iterations is not None]
                # Preserve declared order while de-duping.
                seen: set[str] = set()
                ready = []
                for s in zero_indeg + cycle_steps:
                    if s.id not in seen:
                        ready.append(s)
                        seen.add(s.id)
                # Visit-count per step. Most steps are non-cyclic
                # (cycle_max_iterations is None) and we mark them
                # visited once and never run them again. Cycle
                # steps are tracked via cycle_step_ids and only
                # skipped once their count reaches their cap.
                visited: set[str] = set()
                cycle_visit_counts: dict[str, int] = {}
                # Cycle-reachable steps: any step that appears in
                # any cycle edge (source OR target). They're all
                # eligible for repeated visits up to their cap.
                # Other steps use the original once-only rule.
                cycle_step_ids: set[str] = set()
                for e in plan.edges:
                    if e.cycle:
                        cycle_step_ids.add(e.source)
                        cycle_step_ids.add(e.target)
                queued: set[str] = {s.id for s in ready}
                deferred_mode = False

                def _enqueue_successors(step_id: str, raw_outcome: str) -> None:
                    for e in adjacency.get(step_id, []):
                        if e.condition is not None and (
                            not raw_outcome
                            or e.condition.lower() != raw_outcome.lower()
                        ):
                            continue
                        if e.target in queued:
                            continue
                        # Cycle targets can be re-enqueued even
                        # after one visit, as long as the cap
                        # isn't reached. Non-cycle targets follow
                        # the original "already visited" rule.
                        if e.target in visited:
                            if e.target not in cycle_step_ids:
                                continue
                            cap = by_id.get(e.target)
                            if cap is None or (
                                cycle_visit_counts.get(e.target, 0)
                                >= (cap.cycle_max_iterations or 0)
                            ):
                                continue
                            # Free the slot so this cycle step can
                            # run again, and let it accumulate a
                            # fresh visit-count entry on next pop.
                            visited.discard(e.target)
                        tgt = by_id.get(e.target)
                        if tgt is not None:
                            ready.append(tgt)
                            queued.add(e.target)

                def _matching_edge_exists(step_id: str, raw_outcome: str) -> bool:
                    """Any edge from this step that would activate for
                    the outcome (unconditional, or condition match)."""
                    for e in adjacency.get(step_id, []):
                        if e.condition is None:
                            return True
                        if raw_outcome and e.condition.lower() == raw_outcome.lower():
                            return True
                    return False

                while True:
                    if not ready:
                        if deferred_steps and not halted and not cancelled and not deferred_mode:
                            deferred_mode = True
                            ready = list(deferred_steps)
                            queued = {s.id for s in ready}
                            continue
                        break
                    step_def = ready.pop(0)
                    queued.discard(step_def.id)
                    if step_def.id in visited:
                        continue
                    # Cycle-step visit cap: cycle steps can run
                    # multiple times until they hit their
                    # cycle_max_iterations.
                    if step_def.id in cycle_step_ids:
                        current = cycle_visit_counts.get(step_def.id, 0)
                        cap = step_def.cycle_max_iterations or 0
                        if current >= cap:
                            # Already capped — skip this round.
                            log.info(
                                "step %s reached cycle_max_iterations=%d, skipping",
                                step_def.id, cap,
                            )
                            continue
                    # Cancel check between steps (the v2 GUI sets
                    # status='cancel_requested'; a long step finishes
                    # before we exit).
                    if self._cancel_requested(run_id):
                        cancelled = True
                        break
                    if step_def.defer and not deferred_mode:
                        log.info("step %s deferred; queueing for end-of-run", step_def.id)
                        deferred_steps.append(step_def)
                        # H8 (#169): also re-add to `queued`. The defer
                        # branch runs BEFORE `visited.add(...)` (line 234)
                        # so the id is not yet marked as visited, and the
                        # `queued` set was just discarded at line 221. A
                        # later successor edge that targets this step —
                        # e.g. a sibling step's edge pointing back here —
                        # can therefore re-enqueue the same id through
                        # `_enqueue_successors`, slipping past the
                        # `e.target in queued` dedup and landing the id
                        # in `ready` a second time. Without this guard
                        # the same id would be appended to
                        # `deferred_steps` twice; the deferred drain
                        # would then try to run it twice (the visited
                        # check at line 222 currently masks this from a
                        # double `_run_step`, but the duplicate
                        # `deferred_steps` entry is itself a real bug
                        # for any caller that walks that list). Adding
                        # the id back to `queued` restores the invariant
                        # "every id in `ready` is also in `queued`"
                        # across the defer branch.
                        queued.add(step_def.id)
                        continue
                    if step_def.id in cycle_step_ids:
                        cycle_visit_counts[step_def.id] = cycle_visit_counts.get(step_def.id, 0) + 1
                    visited.add(step_def.id)
                    outcome = self._run_step(
                        plan, step_def, state, run_id, project, ticket_id,
                        prior_result=last_result_data,
                    )
                    # ACCUMULATE carry-forward (see the linear path).
                    # In DAG mode this runs even for failure outcomes:
                    # a routed failure edge (validate --rejected-->
                    # reframe) needs the failing step's record.
                    last_result_data.update(self._carry_forward(state, step_def))
                    raw = str(state.steps.get(step_def.id, {}).get("outcome", ""))
                    if outcome == "halt":
                        # A matching edge beats the halt: failure
                        # outcomes ROUTE when the plan claims them
                        # (rejected → reframe). With no edge, the
                        # halt policy stands.
                        if not _matching_edge_exists(step_def.id, raw):
                            halted = True
                            break
                        log.info("step %s outcome=%s routed by edge (halt overridden)",
                                 step_def.id, raw)
                    _enqueue_successors(step_def.id, raw)
            else:
                for step_def in plan.topological_order():
                    # Cancel check: the v2 GUI sets status='cancel_requested'
                    # via the cancel_run Tauri command. Checked between
                    # steps so a long-running step finishes before we exit
                    # — killing mid-step would leave the worktree in an
                    # inconsistent state.
                    if self._cancel_requested(run_id):
                        cancelled = True
                        break
                    if step_def.defer:
                        log.info("step %s deferred; queueing for end-of-run", step_def.id)
                        deferred_steps.append(step_def)
                        continue
                    outcome = self._run_step(
                        plan, step_def, state, run_id, project, ticket_id,
                        prior_result=last_result_data,
                    )
                    if outcome == "halt":
                        halted = True
                        break
                    # Pull known typed fields forward so subsequent steps
                    # see the populated values (title, body, branch, etc.).
                    # ACCUMULATE (union) rather than replace: each step's
                    # record only carries its own fields, and replacing
                    # dropped fetch's title/body the moment the code step
                    # ran — the validator then saw a blank issue body and
                    # empty coder context (run d233f072). Later steps
                    # override earlier keys on conflict, which is the
                    # intended precedence.
                    last_result_data.update(self._carry_forward(state, step_def))

            # Deferred steps only run when the main loop completed
            # fully — a halt (needs_human) skips them, and a cancel
            # skips them. (Linear plans only: DAG mode drains
            # deferred steps inside its own loop.)
            if not plan.edges and not halted and not cancelled:
                for step_def in deferred_steps:
                    if self._cancel_requested(run_id):
                        cancelled = True
                        break
                    outcome = self._run_step(
                        plan, step_def, state, run_id, project, ticket_id,
                        prior_result=last_result_data,
                    )
                    if outcome == "halt":
                        halted = True
                        break
                    last_result_data.update(self._carry_forward(state, step_def))

            if cancelled:
                self.db.update_run(run_id, status="cancelled",
                                    ended_at=datetime.now(timezone.utc))
                state.status = "cancelled"
            elif not halted:
                # All steps (including deferred) completed successfully
                self.db.update_run(run_id, status="completed",
                                    ended_at=datetime.now(timezone.utc),
                                    branch=state.branch or None,
                                    pr_url=state.pr_url or None)
                state.status = "completed"
        except BaseException as _exc:
            # H10: capture the exception so the outer finally
            # can write a "failed" status. Re-raise so the
            # caller's finally still runs (lock + worktree
            # cleanup) and Python's normal traceback flow is
            # preserved.
            in_flight_exc = _exc
            raise
        finally:
            if not keep_worktree:
                worktree.remove()
            if not skip_lock:
                # Skip when the CLI layer owns the lock lifecycle —
                # releasing here could race the CLI's own release,
                # and release() ownership-tracking would (correctly)
                # refuse to delete a lock we never acquired.
                lock.release()
            # H10: if an unhandled exception escaped the inner try,
            # persist status="failed" + a brief error so `runs show`
            # doesn't leave the row at "running" forever. Guarded by
            # its own try/except so this cleanup never raises.
            if in_flight_exc is not None:
                try:
                    err_msg = (
                        f"{type(in_flight_exc).__name__}: "
                        f"{str(in_flight_exc)[:200]}"
                    )
                    self.db.update_run(
                        run_id,
                        status="failed",
                        ended_at=datetime.now(timezone.utc),
                        error=err_msg,
                    )
                except Exception as cleanup_exc:
                    log.error(
                        "failed to persist failed-status for run %s: %s",
                        run_id, cleanup_exc,
                    )

        return run_id

    def _cancel_requested(self, run_id: str) -> bool:
        """True when the runs row has status='cancel_requested'.

        The v2 GUI's cancel_run Tauri command writes that status; the
        runner polls it between steps. A read failure (DB locked,
        row missing) is treated as "not cancelled" — a transient read
        error must not kill a healthy run.
        """
        try:
            record = self.db.get_run(run_id)
        except Exception:
            return False
        return record is not None and record.status == "cancel_requested"

    # #150 invariant: runs.cost_usd is the SUM of step_results.cost_usd
    # for this run_id. We never write cost_usd via update_run() — only
    # record_step_result touches it, and does so in the same
    # transaction as the row insert. update_run(status=..., ended_at=...)
    # is fine because None means "leave alone" in GameplanDB.update_run.

    def _check_max_cost(
        self,
        run_id: str,
        state: Any,
        step_def: Any,
    ) -> bool:
        """#147: enforce the run-wide --max-cost cap.

        Returns True if the cap was exceeded (caller should halt).
        Returns False if no cap is set or spend is still under it.

        When the cap is breached, persists `status="budget_exceeded"`
        so `gameplan runs show` reports the true final cost + error
        rather than showing "running" indefinitely.

        The DB write is wrapped in a try/except because callers fall
        through to ``return "halt"`` regardless. A failed write used
        to leave the run row at status="running" forever (and could
        even be overwritten to "completed" by the outer loop's
        success branch). Now: on failure, log loudly and re-raise so
        the run is NOT marked halt, and the caller can re-attempt the
        write via the outer finally-block cleanup. We also set
        ``state.status`` BEFORE the write so the outer success
        branch sees the halt signal even if the DB write succeeded
        but a later write by the caller fails.
        """
        cap = getattr(self, "_max_cost_usd", None)
        if cap is None:
            return False
        if state.cost_usd <= cap:
            return False
        log.warning(
            "run halted: cost $%.4f exceeded --max-cost $%.4f",
            state.cost_usd, cap,
        )
        # Mark state as halted BEFORE the DB write so the outer
        # success path can't overwrite this with status="completed"
        # if the write succeeds but a subsequent caller-side write
        # raises.
        state.status = "budget_exceeded"
        try:
            self.db.update_run(
                run_id, status="budget_exceeded",
                ended_at=datetime.now(timezone.utc),
                branch=getattr(state, "branch", None) or None,
                error=(
                    f"step {step_def.step!r}: --max-cost exceeded "
                    f"(spent ${state.cost_usd:.4f} > cap ${cap:.4f})"
                ),
            )
        except Exception as e:
            # The run is honestly halted; we MUST persist this. Surface
            # the error so the caller knows persistence failed, and
            # fall through to the caller's halt path so the lock +
            # worktree cleanup still runs. Returning False here would
            # cause the caller to continue the run with the cap
            # already exceeded — worse than limbo.
            log.error(
                "failed to persist budget_exceeded status for run %s: %s",
                run_id, e,
            )
            raise
        return True

    def _run_step(
        self,
        plan: Gameplan,
        step_def: Step,
        state: RunState,
        run_id: str,
        project: str,
        ticket_id: int,
        prior_result: Optional[dict[str, Any]] = None,
    ) -> str:
        """Run one step (with retry). Returns "halt" if needs_human.

        Otherwise returns "continue" and lets the outer loop proceed
        to the next step.
        """
        # Defer is handled in the caller (_run): deferred steps are
        # queued and executed after all non-deferred steps complete.
        # This method only sees non-deferred steps.

        # Apply overrides
        profile_names = list(step_def.profiles)
        state_overrides = state.overrides if hasattr(state, "overrides") else {}
        if step_def.id in state_overrides:
            profile_names = state_overrides[step_def.id].split(",")

        # Load profiles
        profiles: list[Profile] = []
        for name in profile_names:
            try:
                profiles.append(self.profile_loader.load(name))
            except Exception as e:
                log.warning("profile %r load failed: %s", name, e)

        # Instantiate step
        try:
            step_cls = get_step_class(step_def.step)
        except KeyError as e:
            log.error("step %r not registered: %s", step_def.step, e)
            self.db.update_run(run_id, status="failed",
                                ended_at=datetime.now(timezone.utc),
                                branch=state.branch or None,
                                error=f"step {step_def.step!r} not registered")
            return "halt"

        attempt = 0
        last_step_result: Optional[StepResult] = None
        while attempt < step_def.max_attempts:
            attempt += 1
            step_instance = step_cls()
            log.info("run step id=%s name=%s attempt=%d/%d",
                     step_def.id, step_def.step, attempt, step_def.max_attempts)
            # Build the state dict passed to the step. It carries:
            # - shared run fields (worktree_path, project, ticket_id)
            # - prior step's typed fields carried forward (title, body,
            #   branch, coder_summary, etc.)
            # - fallbacks from the typed RunState for fields not yet carried
            step_state: dict[str, Any] = {
                "worktree_path": getattr(state, "worktree_path", None),
                "project": project,
                "ticket_id": ticket_id,
                # Fast Classifier gate: do_validate_fix reads this to
                # skip the review on trivial diffs (plan-level opt-in).
                "skip_trivial": getattr(step_def, "skip_trivial", False),
                # do_create_pr reads this for the PR draft flag.
                "draft_pr": getattr(step_def, "draft_pr", True),
                # do_run_tests reads these for the project test gate.
                "test_command": getattr(step_def, "test_command", None),
                "test_scheme": getattr(step_def, "test_scheme", None),
                "test_destination": getattr(step_def, "test_destination", None),
            }
            if prior_result:
                step_state.update(prior_result)
            # Backfill missing fields from RunState (so steps don't
            # see None when carry-forward hasn't happened yet)
            for f in ("title", "body", "labels", "branch",
                      "previous_failure_summary", "failures",
                      "expected_branch", "project_dir"):
                if f not in step_state:
                    step_state[f] = getattr(state, f, "")
            try:
                result = step_instance.run(state=step_state, profiles=profiles)
            except Exception as e:
                log.exception("step %s raised: %s", step_def.step, e)
                result = StepResult.failure(error=str(e))

            last_step_result = result
            from gameplan.result_adapter import as_step_record
            record = as_step_record(result)
            state.record_step_result(step_def.id, record)
            # Persist EVERY attempt (success or failure) to SQLite.
            # The worktree is deleted at run end; without this row the
            # model's raw output is unrecoverable and pilot failures
            # are undebuggable (issue #50 RC3).
            try:
                self.db.record_step_result(run_id, step_def.id, attempt, record)
            except Exception as e:
                log.warning("step_results persist failed for %s attempt %d: %s",
                            step_def.id, attempt, e)
            # Cost ledger: one row per attempt, attributed to the
            # profile that produced the result (steps know which
            # profile they used; the runner does not guess).
            profile_name = (
                record.get("profile_name")
                or (profiles[0].name if profiles else step_def.step)
            )
            # #169 / H4: increment state.cost_usd BEFORE the DB write
            # so the next _check_max_cost sees the actual spend even
            # if `record_cost` raises. Previously the increment lived
            # inside the same try block as `record_cost`; a DB hiccup
            # would skip the increment and leave the in-memory
            # counter stale, so a cap breach on the attempt that
            # crossed the cap went undetected and the next attempt
            # still ran. We still re-raise on DB failure (matching
            # the C4 pattern in _check_max_cost) so the caller can
            # route through its cleanup path instead of continuing
            # with a breached cap.
            attempt_cost = float(record.get("cost_usd") or 0.0)
            state.cost_usd += attempt_cost
            try:
                self.db.record_cost(
                    run_id,
                    profile_name,
                    attempt_cost,
                    model=record.get("model") or (profiles[0].model_id if profiles else None),
                )
            except Exception as e:
                log.error(
                    "cost persist failed for %s attempt %d: %s "
                    "(in-memory cost_usd already advanced to $%.4f)",
                    step_def.id, attempt, e, state.cost_usd,
                )
                raise
            # Budget enforcement (#93): per-profile cap. If the active
            # profile has exceeded its budget_usd, halt as needs_human
            # — retrying will not lower the cost. Operator can resume
            # by raising the cap and resuming the run.
            if not self.allow_budget_overrun:
                bound_profile = None
                for p in profiles or []:
                    if p.name == profile_name:
                        bound_profile = p
                        break
                try:
                    BudgetEnforcer().check(
                        self.db, run_id, bound_profile, profile_name,
                        record.get("model"),
                    )
                except BudgetExceeded as be:
                    log.warning(
                        "step %s halted: %s (cap=$%.4f spent=$%.4f)",
                        step_def.step, be.profile_name, be.cap_usd, be.spent_usd,
                    )
                    self.db.update_run(
                        run_id, status="needs_human",
                        ended_at=datetime.now(timezone.utc),
                        branch=state.branch or None,
                        error=(
                            f"step {step_def.step!r}: budget_exceeded "
                            f"(profile {be.profile_name!r} spent "
                            f"${be.spent_usd:.4f} > cap ${be.cap_usd:.4f})"
                        ),
                    )
                    state.status = "needs_human"
                    return "halt"
            # Hard run-wide cap (#147): if the operator passed
            # `--max-cost N`, halt the run as soon as the cumulative
            # spend crosses it. Distinct from #93's per-profile cap
            # because runaway retries in any single step can blow
            # past the profile budget, but the operator-set
            # run-wide ceiling is the ultimate brake. We use the
            # in-memory `state.cost_usd` (cheaper than re-summing
            # step_results each step) and persist before halting so
            # `runs show` reports the actual amount spent.
            if self._check_max_cost(run_id, state, step_def):
                return "halt"
            # Propagate branch to top-level state so update_run()
            # calls see the coder's branch even on a failed validator
            # retry. Without this, state.branch stays None and the
            # persisted branch is empty (issue #48 Bug 1).
            if record.get("branch"):
                state.branch = record["branch"]
            # Same for pr_url: do_create_pr returns it, but without
            # propagation the runs table never sees it and the pilot's
            # shippable-artifact check fails on a real PR (run 7204f630
            # opened PR #606 while the run row showed pr_url=NULL).
            if record.get("pr_url"):
                state.pr_url = record["pr_url"]

            # Map any non-failure outcome to "continue". Step authors
            # can return any string they like; the runner only treats
            # known failure-mode strings as halt/continue gates.
            outcome = result.outcome
            if outcome in ("success", "fixed", "verified", "passed",
                           "fetched", "already-fixed", "discovered-on-main",
                           "trivial-skip", "no-op", "merged",
                           "trivial", "significant", "reframed",
                           "resolved"):
                log.info("step %s succeeded (outcome=%s) on attempt %d",
                         step_def.step, outcome, attempt)
                return "continue"

            if outcome in ("needs_human", "cannot-fix"):
                # cannot-fix is the agent's honest "this ticket is
                # blocked" verdict (e.g. the only lever was reverted
                # as a regression, or verification needs
                # infrastructure the pipeline doesn't have). Retrying
                # cannot change that — halt for a human decision
                # instead of burning attempts (run d233f072: coder
                # correctly concluded cannot-fix for project#596, runner
                # retried it twice anyway).
                log.info("step %s halted: %s", step_def.step, outcome)
                self.db.update_run(
                    run_id, status="needs_human",
                    ended_at=datetime.now(timezone.utc),
                    branch=state.branch or None,
                    error=f"step {step_def.step!r}: {outcome}",
                )
                state.status = "needs_human"
                return "halt"

            # Failure path: check if retryable
            should_retry = (
                step_def.retry_on
                and attempt < step_def.max_attempts
            )
            if should_retry:
                # Check if error_category is set on the result. Works for
                # both typed Result dataclasses and StepResult.
                err = None
                if hasattr(result, "error_category"):
                    err = result.error_category
                elif hasattr(result, "data") and isinstance(result.data, dict):
                    err = result.data.get("error_category")
                if err is None or err in step_def.retry_on:
                    # Capture the prior failure so the next attempt's
                    # prompt can see WHY the previous try failed. Without
                    # this, retries loop on the exact same input and
                    # deterministically fail the same way (epic #9 pilot
                    # caught this on project#596).
                    prev_summary = getattr(result, "summary", "") or ""
                    prev_branch = getattr(result, "branch", "") or state.branch
                    state.previous_failure_summary = prev_summary
                    existing_failures = list(state.failures or [])
                    existing_failures.append({
                        "step": step_def.step,
                        "attempt": attempt,
                        "summary": prev_summary,
                        "branch": prev_branch,
                    })
                    state.failures = existing_failures
                    # Also patch the in-memory step result so the
                    # carry_forward picks up previous_failure_summary
                    # on the next attempt. Without this, carry_forward
                    # reads from state.step_result(step_def.id), which
                    # was recorded BEFORE we wrote state.previous_failure_summary.
                    try:
                        last_record = state.steps.get(step_def.id, {})
                        if isinstance(last_record, dict):
                            last_record["previous_failure_summary"] = prev_summary
                            last_record["failures"] = list(existing_failures)
                    except Exception:
                        pass
                    log.info("step %s failed (attempt %d/%d), retrying with prior failure context (%d chars)",
                             step_def.step, attempt, step_def.max_attempts,
                             len(prev_summary))
                    continue
            log.warning("step %s failed (attempt %d/%d), not retrying",
                        step_def.step, attempt, step_def.max_attempts)
            break

        # Exhausted max_attempts without success
        self.db.update_run(
            run_id, status="failed",
            ended_at=datetime.now(timezone.utc),
            branch=state.branch or None,
            error=f"step {step_def.step!r} exhausted {step_def.max_attempts} attempts",
        )
        state.status = "failed"
        return "halt"

    def _carry_forward(
        self,
        state: RunState,
        step_def: Step,
    ) -> dict[str, Any]:
        """Pull typed fields forward from the most recent step result.

        Steps return typed Result dataclasses (FetchIssueResult,
        AttemptFixResult, ...). The runner unpacks them via
        as_step_record. This method extracts a flat dict of fields
        that subsequent steps expect to see (title, body, branch,
        coder_summary, etc.).

        Avoids round-tripping the entire result — we just pull the
        fields we know are useful.
        """
        record = state.step_result(step_def.id) or {}
        out: dict[str, Any] = {}
        for key in ("title", "body", "labels", "branch",
                    "issue_number", "expected_branch",
                    "coder_summary", "is_on_main", "summary",
                    "issue", "previous_failure",
                    "previous_failure_summary",
                    "failures", "diff",
                    # do_create_pr → do_merge_pr: the URL to merge.
                    # openspec_context: fetch → code plan injection.
                    # reframe_guidance: reframe → code-retry.
                    # (Run f854bfd3: pr_url never reached the merge
                    # step — a real run ends up "nothing to merge".)
                    "pr_url", "openspec_context", "reframe_guidance"):
            if key in record and record[key] not in (None, "", []):
                out[key] = record[key]
        return out
