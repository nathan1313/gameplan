## 1. AttemptFixResult

- [ ] 1.1 Add `diff: str = ""` field to AttemptFixResult.

## 2. do_attempt_fix

- [ ] 2.1 In `_attempt_one`, after a successful hermes call, capture the diff via branch.get_branch_diff(cwd, branch). Truncate to 8000 chars.
- [ ] 2.2 Set the result.diff field.

## 3. Runner

- [ ] 3.1 Add `diff` to the keys iterated in `_carry_forward` (runner.py:293).

## 4. Tests

- [ ] 4.1 successful fix -> non-empty diff.
- [ ] 4.2 already-fixed -> empty diff + is_on_main=True.
- [ ] 4.3 MoA fallback -> diff from the fallback profile's branch.

## 5. Validation

- [ ] 5.1 pytest baseline 157+ passing.
- [ ] 5.2 openspec validate.
