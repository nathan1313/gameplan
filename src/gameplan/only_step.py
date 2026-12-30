"""Plan-truncation helpers for `gameplan run --only-step <step_id>`.

Issue #111.

When the operator passes `--only-step <step_id>` to `gameplan run`, we want
to:

1. Run every step declared BEFORE the named one (so state is hydrated).
2. Run the named step itself.
3. STOP — do not run anything declared after.

This is the "replay a single step from a failed run" affordance the CLI
advertises in `runs show`. State reconstruction works because every prior
step is genuinely executed; we don't have to invent or persist `state_delta`.

What we deliberately do NOT do in v1:

- We do NOT honor `edges`. Linear plans only. Edge-based plans raise
  `OnlyStepEdgesUnsupported`. (DAG truncation is a separate concern;
  the v1 ergonomics sprint scope is bounded.)
- We do NOT allow `--only-step` on a deferred step. Deferred steps run
  after all non-deferred steps; if the operator wants to test the
  deferred step, rerun the plan without `--only-step`. (Future: a
  `--include-deferred-step <id>` flag.)
- We do NOT preserve the prior run's worktree. Each `--only-step` run
  creates a fresh worktree. This keeps the contract simple: the prior
  run's state lives in the file system + Git history; the new run
  re-applies it from scratch via the prior steps.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Iterable

from gameplan.plan import Gameplan, Step


class OnlyStepEdgesUnsupported(ValueError):
    """`--only-step` doesn't yet support edge-based (DAG) plans."""


class OnlyStepDeferredUnsupported(ValueError):
    """`--only-step` cannot target a deferred step in v1."""

    def __init__(self, step_id: str) -> None:
        super().__init__(
            f"step {step_id!r} is deferred; --only-step cannot target a deferred "
            "step in v1. Rerun the plan without --only-step to exercise the "
            "deferred step."
        )
        self.step_id = step_id


class OnlyStepNotFound(ValueError):
    """The plan does not contain a step with the given id."""

    def __init__(self, plan_name: str, step_id: str, available: Iterable[str]) -> None:
        ids = ", ".join(sorted(available))
        super().__init__(
            f"plan {plan_name!r} has no step {step_id!r}. "
            f"Available step ids: {ids}"
        )
        self.plan_name = plan_name
        self.step_id = step_id
        self.available = sorted(available)


def truncate_plan_to_step(plan: Gameplan, step_id: str) -> Gameplan:
    """Return a new Gameplan containing steps up to and including `step_id`.

    Walks `plan.steps` in declared order; the returned plan holds every
    step whose index <= the index of `step_id`, with all subsequent steps
    dropped.

    Raises:
      OnlyStepEdgesUnsupported: if `plan.edges` is non-empty (v1 limitation).
      OnlyStepDeferredUnsupported: if the named step has `defer=True`.
      OnlyStepNotFound: if no step in the plan matches `step_id`.
    """
    if plan.edges:
        raise OnlyStepEdgesUnsupported(
            "plans with an explicit `edges` DAG are not supported by "
            "--only-step in v1; use a linear plan or remove the `edges` field."
        )

    target_idx: int | None = None
    target_step: Step | None = None
    for idx, s in enumerate(plan.steps):
        if s.id == step_id:
            target_idx = idx
            target_step = s
            break

    if target_idx is None or target_step is None:
        raise OnlyStepNotFound(plan.name, step_id, [s.id for s in plan.steps])

    if target_step.defer:
        raise OnlyStepDeferredUnsupported(step_id)

    truncated_steps = plan.steps[: target_idx + 1]
    return replace(
        plan,
        steps=truncated_steps,
        edges=[],  # v1 contract: --only-step plans have no edges
    )


def format_only_step_banner(
    plan: Gameplan,
    step_id: str,
    original_step_count: int,
) -> str:
    """One-line banner printed at run start when --only-step is set.

    `plan` is the *truncated* plan (steps up to and including the named one).
    `original_step_count` is the count BEFORE truncation; we use it to
    tell the operator how many later steps we skipped.
    """
    included_ids = [s.id for s in plan.steps]
    skipped = original_step_count - len(included_ids)
    return (
        f"--only-step {step_id!r}: running [{', '.join(included_ids)}] "
        f"({len(included_ids)} of {original_step_count} steps); "
        f"skipping {skipped} later steps"
    )
