"""DoHaltStep — minimal step that halts the run with status=needs_human.

Purpose: explicit termination node for DAG branches that should not
proceed. Replaces ad-hoc `needs_human` step names in plan YAML
(which previously weren't registered and broke `gameplan plan validate`).

Returns `StepResult(outcome="needs_human")` unconditionally. The
runner treats `outcome == "needs_human"` as a halt; the run ends with
status="needs_human" and the operator sees the summary line in
`gameplan runs show <run_id>`.

No state is read or written. No LLM call. No cost. The step is
intentionally trivial — it's a DAG graph terminator, nothing more.

Usage in a plan YAML:

    - id: halt
      step: do_halt
      profiles: []

    edges:
      - {source: validate, target: halt, condition: rejected}
"""

from __future__ import annotations

from typing import Any

from gameplan.step import Step, StepResult, step


@step
class DoHaltStep(Step):
    """Halt the run with status=needs_human. Pure terminator."""

    EXPECTED_OUTCOMES: tuple[str, ...] = ("needs_human",)

    name = "do_halt"

    def run(self, state: dict[str, Any], profiles: list[Any]) -> StepResult:
        del state, profiles  # unused
        return StepResult(
            outcome="needs_human",
            data={
                "summary": "halt: branch reached do_halt (operator handoff)",
            },
        )
