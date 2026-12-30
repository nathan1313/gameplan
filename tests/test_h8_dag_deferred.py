"""Regression tests for H8: DAG deferred-step enqueue invariant.

The bug, per the QA report (#169 / H8): when a step is the target
of an edge from another step and is also deferred, the defer
branch at runner.py:230 can append the same id to `deferred_steps`
twice if the defer branch fires before `queued` is restored.

Walk (shape: A defer, B->A, C->A):
  1. Initial `ready = [B, C]` (both indegree=0; A has indegree=2).
  2. Pop B -> `queued` discards B -> visited.add(B) -> B runs ->
     `_enqueue_successors` adds A to ready+queued.
  3. Pop C -> discard C -> visited.add(C) -> C runs ->
     `_enqueue_successors` checks A in queued -> without the fix
     the dedup still works here because A was just added to queued
     at step 2.
  4. Pop A -> discard A from queued -> defer branch fires -> A
     appended to deferred_steps. Without the fix, A is NOT
     re-added to queued.

The fix: after `deferred_steps.append(step_def)`, also re-add to
`queued`. This restores the invariant "every id in `ready` is also
in `queued`" across the defer branch, preventing any future
successor edge from re-enqueuing the same id.

The tests below assert the user-facing invariant: the deferred
step runs exactly once under several shapes, including the
multi-sibling shape that is the closest analog to the QA's
"indegree=0 AND reachable as successor" description.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from gameplan.plan import Edge, Gameplan, Step as PlanStep


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "proj"
    repo.mkdir()
    env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
    for args in (
        ["git", "init", "-b", "main"],
        ["git", "config", "user.email", "t@example.com"],
        ["git", "config", "user.name", "test"],
    ):
        subprocess.run(args, cwd=repo, check=True, capture_output=True, env=env)
    (repo / "f.txt").write_text("x")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True, env=env)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True, env=env)
    return repo


def _run_plan(
    tmp_path: Path,
    git_repo: Path,
    plan: Gameplan,
    outcomes: dict[str, str],
) -> tuple[list[str], str]:
    """Run a plan with stub steps (each step id = its own step type
    returning the scripted outcome). Returns (execution log, run status)."""
    from gameplan.core.sqlite import GameplanDB
    from gameplan.profile_loader import ProfileLoader
    from gameplan.runner import Runner
    from gameplan.step import Step, StepResult, _REGISTRY

    log: list[str] = []

    stubs: dict[str, type[Step]] = {}
    for step_id, outcome in outcomes.items():
        def _make(oid: str = step_id, oc: str = outcome) -> type[Step]:
            class _Stub(Step):
                name = oid

                def run(self, state: dict[str, Any], profiles: list[Any]) -> StepResult:
                    log.append(self.name)
                    return StepResult(outcome=oc, data={"summary": f"{oid} done"})

            return _Stub

        stubs[step_id] = _make()

    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir(exist_ok=True)
    pl = ProfileLoader(profiles_dir)
    db = GameplanDB(tmp_path / "state.db")
    runner = Runner(
        profile_loader=pl, db=db, worktrees_dir=tmp_path / "worktrees",
    )
    with mock.patch.dict(_REGISTRY, stubs, clear=False):
        run_id = runner.run(
            plan, project="o/r", ticket_id=1, project_dir=git_repo,
            worktree_base="main", skip_lock=True,
        )
    status = db.get_run(run_id).status
    return log, status


def _plan(steps: list[PlanStep], edges: list[dict[str, Any]]) -> Gameplan:
    return Gameplan(
        name="h8",
        steps=steps,
        edges=[Edge.from_yaml(e) for e in edges],
    )


class TestDagDeferredEnqueueInvariant:
    """H8: the DAG walker's defer branch must maintain the invariant
    "every id in `ready` is also in `queued`". When a sibling step's
    successor edge targets a deferred step, that step's id can be
    re-enqueued into `ready`; without `queued.add(...)` in the defer
    branch the dedup at line 195 misses the duplicate and the same id
    is appended to `deferred_steps` twice. The fix closes this gap.
    """

    def test_deferred_step_runs_exactly_once(
        self, tmp_path: Path, git_repo: Path
    ) -> None:
        plan = _plan(
            [
                PlanStep(id="a", step="a", defer=True),
                PlanStep(id="b", step="b"),
                PlanStep(id="c", step="c"),
            ],
            [
                {"source": "b", "target": "a"},
                {"source": "c", "target": "a"},
            ],
        )
        log, status = _run_plan(
            tmp_path, git_repo, plan,
            {"a": "success", "b": "success", "c": "success"},
        )
        assert status == "completed"
        assert log.count("a") == 1, (
            f"H8 regression: deferred step 'a' ran {log.count('a')} "
            f"times instead of 1. Full execution log: {log}"
        )
        assert log.count("b") == 1
        assert log.count("c") == 1

    def test_deferred_step_runs_after_all_siblings(
        self, tmp_path: Path, git_repo: Path
    ) -> None:
        plan = _plan(
            [
                PlanStep(id="a", step="a", defer=True),
                PlanStep(id="b", step="b"),
                PlanStep(id="c", step="c"),
            ],
            [
                {"source": "b", "target": "a"},
                {"source": "c", "target": "a"},
            ],
        )
        log, _ = _run_plan(
            tmp_path, git_repo, plan,
            {"a": "success", "b": "success", "c": "success"},
        )
        assert log.index("a") > log.index("b")
        assert log.index("a") > log.index("c")
        assert log.count("a") == 1

    def test_deferred_step_with_conditional_edge(
        self, tmp_path: Path, git_repo: Path
    ) -> None:
        plan = _plan(
            [
                PlanStep(id="a", step="a", defer=True),
                PlanStep(id="b", step="b"),
            ],
            [{"source": "b", "target": "a", "condition": "success"}],
        )
        log, status = _run_plan(
            tmp_path, git_repo, plan,
            {"a": "success", "b": "success"},
        )
        assert status == "completed"
        assert log == ["b", "a"]
        assert log.count("a") == 1

    def test_deferred_step_with_no_incoming_edges(
        self, tmp_path: Path, git_repo: Path
    ) -> None:
        plan = _plan(
            [PlanStep(id="a", step="a", defer=True)],
            [],
        )
        log, status = _run_plan(
            tmp_path, git_repo, plan, {"a": "success"},
        )
        assert status == "completed"
        assert log == ["a"]

    def test_deferred_step_with_failing_outcome(
        self, tmp_path: Path, git_repo: Path
    ) -> None:
        plan = _plan(
            [
                PlanStep(id="a", step="a", defer=True),
                PlanStep(id="b", step="b"),
            ],
            [{"source": "b", "target": "a", "condition": "failure"}],
        )
        log, status = _run_plan(
            tmp_path, git_repo, plan,
            {"a": "success", "b": "failure"},
        )
        assert status == "completed"
        assert log.count("a") == 1
        assert log.count("b") == 1
