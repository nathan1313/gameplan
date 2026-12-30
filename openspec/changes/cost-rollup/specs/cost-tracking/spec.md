## Purpose

Capability for cost visibility across runs, profiles, tickets, and time
periods. Builds on the existing `cost_ledger` SQLite table.

## ADDED Requirements

### Requirement: Project-wide cost rollup is queryable

The system MUST provide a way to compute total spend across all runs
in a given month, grouped by profile (default) or by ticket.

#### Scenario: gameplan cost prints current-month per-profile rollup
- **WHEN** the operator runs `gameplan cost` with no arguments
- **THEN** the system prints the current month's per-profile rollup: one line per profile with `profile_name  $amount_usd`. Sorted descending by amount.

#### Scenario: --month selects a specific month
- **WHEN** the operator runs `gameplan cost --month 2026-09`
- **THEN** the system prints the September 2026 rollup using the same profile grouping. Months with zero spend print `(no spend in 2026-09)` and exit 0.

#### Scenario: --by ticket groups by ticket instead of profile
- **WHEN** the operator runs `gameplan cost --by ticket`
- **THEN** the system prints one line per ticket with `ticket_id  $amount_usd`. The `--month` flag composes.

#### Scenario: positional <ticket> still works
- **WHEN** the operator runs `gameplan cost 573`
- **THEN** the system prints `ticket 573: $X.XXXX` (existing per-ticket behavior preserved).

### Requirement: CostLedger.get_rollup exists

`CostLedger` MUST expose a `get_rollup(by, month)` method that returns
a `dict[str, float]` keyed by the grouping dimension.

#### Scenario: by="profile" returns profile -> amount
- **WHEN** `get_rollup(by="profile", month="2026-09")` is called against a seeded ledger
- **THEN** the returned dict maps profile names to USD totals. Multiple runs on the same profile in the month sum.

#### Scenario: by="ticket" returns ticket_id -> amount
- **WHEN** `get_rollup(by="ticket")` is called
- **THEN** the returned dict maps ticket_id (as str) to USD totals.

### Requirement: Test coverage MUST pass on the post-change tree

New tests MUST cover at least: rollup by profile with seeded data, rollup by ticket, --month filter, and the unchanged positional `<ticket>` path. Baseline pytest count rises by 4+.

#### Scenario: pytest passes with new rollup tests
- **WHEN** `pytest` is run after the change
- **THEN** baseline (125+) tests still pass and the new rollup tests pass. No SQL injection or un-parameterized query in the rollup SQL.
