## Why

`gameplan cost` currently prints "(no project-wide rollup yet — pass a
ticket_id)" when invoked without arguments. Operators running a batch
of `gameplan run` invocations can't see total spend per profile, per
project, or per month without manually aggregating per-ticket outputs.
The pilot's AC #5 ("Cost ledger has entries per profile used") and the
operator-facing CLI surface require per-profile rollups as a first-class
feature.

## What Changes

- Extend `CostLedger` with `get_rollup(by="profile"|"ticket", month=None)`.
- Extend `cmd_cost` in `src/gameplan/cli.py` to support `--month YYYY-MM`, `--by {profile,ticket}` (default `profile`).
- Without arguments, print current month's per-profile rollup (instead of the placeholder).
- New tests in `tests/test_cli.py` (or a new `tests/test_cost.py`) covering rollup queries against a seeded cost_ledger.

## Capabilities

### New Capabilities
- `cost-tracking`: project-wide and per-month cost rollups, queryable by profile or ticket.

### Modified Capabilities
- (none)

## Impact

- `src/gameplan/cli.py` (`cmd_cost` signature change; back-compat preserved for `<ticket>` positional form).
- `src/gameplan/github.py` (`CostLedger.get_rollup` new method).
- Tests: `tests/test_cli.py` and possibly new `tests/test_cost.py`.
- Operator-facing: documented in `gameplan cost --help`.
