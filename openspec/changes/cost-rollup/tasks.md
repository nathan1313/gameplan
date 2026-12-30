## 1. CostLedger.get_rollup method

- [ ] 1.1 Add `CostLedger.get_rollup(by: str, month: str | None = None) -> dict[str, float]` in `src/gameplan/github.py`. `by` is `"profile"` or `"ticket"`. `month` is `"YYYY-MM"` or None (current month).
- [ ] 1.2 Parameterize SQL (no f-string interpolation of user input).
- [ ] 1.3 Add docstring with examples.

## 2. cmd_cost CLI extension

- [ ] 2.1 Add `--month` and `--by` flags to `cost_p` in `src/gameplan/cli.py`.
- [ ] 2.2 Rewrite the no-args branch to call `get_rollup("profile", current_month)` and print the result.
- [ ] 2.3 Add `--by ticket` branch.
- [ ] 2.4 Preserve the existing `cost <ticket>` positional path.

## 3. Tests

- [ ] 3.1 `tests/test_cli.py`: rollup by profile with seeded data.
- [ ] 3.2 `tests/test_cli.py`: rollup by ticket.
- [ ] 3.3 `tests/test_cli.py`: empty month returns no spend.
- [ ] 3.4 `tests/test_cli.py`: positional ticket path still works (regression guard).

## 4. Validation

- [ ] 4.1 `pytest` — baseline 125+ tests pass.
- [ ] 4.2 `openspec validate cost-rollup`.
