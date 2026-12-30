## Why

Epic #5 AC #3: `do_attempt_fix` returns success only on a real
`OUTCOME: fixed` line — NOT on `already-fixed` or `cannot-fix`.
AC #4: `do_validate_fix` returns success only on VERIFIED — REJECTED
is not success. The current implementation returns the raw hermes
outcome, which works mechanically but the runner's retry logic
treats `already-fixed` / `rejected` as regular outcomes and
re-runs the step. That's wasteful: a "cannot-fix" report should not
trigger another coder call.

## What Changes

- Map hermes outcomes to step outcomes inside `do_attempt_fix` and `do_validate_fix`:
  - `do_attempt_fix`: `fixed` -> `success`; `already-fixed` -> `discovered-on-main`; `cannot-fix` -> `cannot-fix`; `needs-human` -> `needs-human`; `infra-failure` -> `infra-failure`.
  - `do_validate_fix`: `verified` -> `success`; `rejected` -> `rejected`; others passthrough.
- Add explicit unit tests covering each mapping.
- No change to `gameplan/hermes.py:_parse_output` — the mapping is at the step boundary.

## Capabilities

### Modified Capabilities
- `steps`: the mapping from hermes-parsed outcomes to step-result outcomes is now pinned by spec.

## Impact

- `src/gameplan/steps/do_attempt_fix.py`
- `src/gameplan/steps/do_validate_fix.py`
- `tests/test_steps/test_do_attempt_fix.py` (new cases)
- `tests/test_steps/test_do_validate_fix.py` (new cases)
- `src/gameplan/runner.py` — no behavior change; the retry policy already keys on the outcome strings.
