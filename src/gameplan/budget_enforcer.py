"""budget_enforcer — enforce profile budget_usd as a hard per-run cap.

Background: SPEC.md §268 lists profile budget enforcement as an open
question — whether a step's `profiles=[a, b, c]` consumes budgets a,
b, c even when a succeeds first (MoA first-success). v1 was
"conservative: yes, every profile that runs consumes its budget"
and the budget was NOT actually enforced anywhere — cost_ledger was
written but never read for a cap check. This module closes that gap.

Behavior:
- Profiles may set `budget_usd: <float>`. None = no cap (e.g. OAuth
  providers where cost is not token-billable; per profile.py docstring).
- Each profile in a run has its own cap. Budgets are per-profile,
  NOT per-run: profile a's budget is independent of profile b's.
- After every cost_ledger insert, the runner asks BudgetEnforcer
  whether the active profile is now over cap. If yes, the step is
  halted with outcome="budget_exceeded" and the run goes to
  status="needs_human" (operator decision: raise the cap, drop the
  step, accept the loss).
- An escape hatch (`allow_budget_overrun=True`) on the runner skips
  the check. The CLI exposes it as `--allow-budget-overrun`.

Why halt as needs_human instead of failed:
- "failed" implies retry might fix it. Running again will not lower
  the cost.
- "needs_human" already has a clear SQLite + dashboard signal path.
- Operator can resume by editing the profile's budget_usd and
  re-running from the failed step (resume.py is the existing mechanism).
"""

from __future__ import annotations

from dataclasses import dataclass

from gameplan.profile import Profile


@dataclass(frozen=True)
class BudgetExceeded(Exception):
    """Raised by BudgetEnforcer when the active profile has spent
    past its budget_usd. Carries enough context for the runner to
    record a clean failure with no guessing."""

    profile_name: str
    cap_usd: float
    spent_usd: float
    profile_model: str | None

    def __str__(self) -> str:  # pragma: no cover (cosmetic)
        return (
            f"profile {self.profile_name!r} exceeded budget: "
            f"spent ${self.spent_usd:.4f} > cap ${self.cap_usd:.4f}"
        )


class BudgetEnforcer:
    """Track per-profile spend within a single run and enforce caps.

    Usage from the runner:

        enforcer = BudgetEnforcer(allow_overrun=False)
        for attempt in attempts:
            result = step.run(...)
            db.record_cost(run_id, profile_name, cost, model)
            enforcer.check(profile, profile_name, model)   # raises on over-cap

    The enforcer is intentionally stateless re: persistence — the
    runner is the source of truth for cost_ledger. We just sum the
    rows in the ledger for the current profile on each check, so
    we cannot drift from what's persisted.

    spend_so_far is computed lazily inside check() so the enforcer
    can be reused across multiple step invocations without state
    staleness. The trade-off is an extra SELECT per check; cost is
    cheap relative to a model call so this is fine.
    """

    def __init__(self, allow_overrun: bool = False) -> None:
        self.allow_overrun = allow_overrun

    def check(
        self,
        db,                          # GameplanDB — duck-typed; avoid an import cycle
        run_id: str,
        profile: Profile | None,
        profile_name_fallback: str,
        model: str | None,
    ) -> None:
        """Raise BudgetExceeded if the profile's per-run cap is blown.

        `profile` may be None if the step didn't bind to a profile
        (e.g. fetch_issue uses profiles=[]). In that case there is
        nothing to enforce; return silently.

        `profile_name_fallback` is used when profile is None but the
        step still wrote a cost_ledger row (the ledger requires a
        profile name). With no profile and no budget, we have no cap
        to enforce, so the check is a no-op.
        """
        if self.allow_overrun:
            return
        if profile is None:
            return
        if profile.budget_usd is None:
            return  # subscription / OAuth model — no cap
        spent = self._spend(db, run_id, profile.name)
        if spent > profile.budget_usd:
            raise BudgetExceeded(
                profile_name=profile.name,
                cap_usd=profile.budget_usd,
                spent_usd=spent,
                profile_model=model,
            )

    def _spend(self, db, run_id: str, profile_name: str) -> float:
        """Sum cost_ledger.amount_usd for (run_id, profile_name)."""
        # Inline import keeps module import graph flat when budget
        # enforcement is unused (e.g. test harnesses that mock the DB).
        from gameplan.core.sqlite import GameplanDB  # noqa: F401
        # db is a GameplanDB; the helper sums via cost_total-style SQL.
        with db._conn() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(amount_usd), 0) FROM cost_ledger "
                "WHERE run_id = ? AND profile = ?",
                (run_id, profile_name),
            ).fetchone()
        return float(row[0]) if row else 0.0