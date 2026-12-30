"""DoCheckBudgetStep — abort the current run when its spend exceeds a threshold.

Used inline to enforce a per-ticket cost cap on unattended
runs (e.g. an overnight sweep or a do_dispatch_batch that
might otherwise blow through the operator's daily budget
before any human sees it).

The CostLedger records cumulative spend per ticket_id. This
step compares the running total against state.check_budget_max_usd
and either passes (success with remaining_usd in data) or
halts (needs_human with spent/max in data).

This is a SAFE gate — failing the budget check halts the plan
rather than failing it, so the run history surfaces a
budget-exceeded needs_human outcome the operator can review,
not a runtime error.

State keys read:
    state.check_budget_max_usd          float, required
    state.check_budget_ticket_id        int,    optional (default: from state.ticket_id or 0)
    state.ticket_id                     int,    fallback ticket source

Outcomes:
    success         spend < threshold; data: {spent_usd, max_usd, remaining_usd, ticket_id}
    needs_human     spend >= threshold; data: {reason: "budget_exceeded", spent_usd,
                    max_usd, remaining_usd, ticket_id}

Result.data is recorded under state.steps[<step_id>] by the runner (via
as_step_record). Downstream steps that need to read it should use
state.step_result(step_id) — these values do NOT land on the top-level
state dict.

If you need the spent/remaining values at the top level for branching,
set state.check_budget_* keys explicitly before calling this step.
"""

from __future__ import annotations

from gameplan.github import get_cost_ledger
from gameplan.step import Step, StepResult, step


@step
class DoCheckBudgetStep(Step):
    name = "do_check_budget"

    def run(self, state: dict, profiles: list) -> StepResult:
        max_usd = state.get("check_budget_max_usd")
        if max_usd is None:
            return StepResult.failure(
                error="state.check_budget_max_usd is required",
            )
        try:
            max_usd = float(max_usd)
        except (TypeError, ValueError):
            return StepResult.failure(
                error=f"check_budget_max_usd must be numeric, got {max_usd!r}",
            )

        ticket_id = state.get("check_budget_ticket_id") or state.get("ticket_id")
        if ticket_id is None:
            return StepResult.failure(
                error="state.check_budget_ticket_id (or state.ticket_id) is required",
            )
        try:
            ticket_id = int(ticket_id)
        except (TypeError, ValueError):
            return StepResult.failure(
                error=f"ticket_id must be int, got {ticket_id!r}",
            )

        ledger = get_cost_ledger()
        spent = ledger.get_total(ticket_id)
        remaining = max_usd - spent

        if spent >= max_usd:
            return StepResult(
                outcome="needs_human",
                data={
                    "reason": "budget_exceeded",
                    "spent_usd": spent,
                    "max_usd": max_usd,
                    "remaining_usd": remaining,
                    "ticket_id": ticket_id,
                },
            )

        return StepResult.success(
            spent_usd=spent,
            max_usd=max_usd,
            remaining_usd=remaining,
            ticket_id=ticket_id,
        )
