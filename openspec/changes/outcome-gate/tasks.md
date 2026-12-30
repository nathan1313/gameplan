## 1. do_attempt_fix mapping

- [ ] 1.1 Add an `_map_outcome(hermes_outcome: str) -> str` helper inside `do_attempt_fix.py`.
- [ ] 1.2 Replace the raw `outcome=result.outcome` line with `outcome=_map_outcome(result.outcome)`.
- [ ] 1.3 Add the mapping table as a module-level constant + docstring.

## 2. do_validate_fix mapping

- [ ] 2.1 Add an `_map_outcome(hermes_outcome: str) -> str` helper inside `do_validate_fix.py`.
- [ ] 2.2 Replace the raw outcome line with the mapped value.

## 3. Tests

- [ ] 3.1 `tests/test_steps/test_do_attempt_fix.py`: parametric test iterating over the mapping table; assert each `AttemptFixResult.outcome` value.
- [ ] 3.2 `tests/test_steps/test_do_validate_fix.py`: parametric test for the validator mapping.

## 4. Validation

- [ ] 4.1 `pytest` — baseline 125+ tests pass.
- [ ] 4.2 `openspec validate outcome-gate`.
