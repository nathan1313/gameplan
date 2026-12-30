## Why

Epic #5 AC #3 says do_attempt_fix is "MoA-aware: when multiple profiles, fires first, falls back to second on parse-miss / infra-failure, **records diff**." The MoA fallback shipped in #31 but the "records diff" half is missing — the step does not capture the diff in its return value, so downstream consumers (do_validate_fix, do_create_pr) cannot tell what changed.

## What Changes

- AttemptFixResult gains a `diff: str = ""` field that captures the unified diff between origin/main and the resulting branch.
- do_attempt_fix populates `diff` after a successful hermes call (or after the MoA loop ends, using the final successful branch).
- If no commits ahead of origin/main (already-fixed case), `diff` is empty string and `is_on_main` is True.
- The runner's _carry_forward (runner.py:293) already includes a list of forwarded keys; add `diff` so subsequent steps (do_validate_fix) can read it.
- tests/test_steps/test_do_attempt_fix.py covers:
  - successful fix -> diff is non-empty
  - already-fixed -> diff is empty + is_on_main True
  - MoA fallback that lands on a successful profile -> diff is non-empty (from the fallback profile's branch)

## Capabilities

### Modified Capabilities
- `steps`: do_attempt_fix now records the diff in its return value, and the runner carries it forward.

## Impact

- src/gameplan/steps/do_attempt_fix.py
- src/gameplan/steps/_helpers/results.py (add `diff: str` to AttemptFixResult)
- src/gameplan/runner.py (add `diff` to _carry_forward)
- tests/test_steps/test_do_attempt_fix.py
