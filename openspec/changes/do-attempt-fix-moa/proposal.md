## Why

Epic #5 AC #3 says do_attempt_fix is "MoA-aware: when multiple profiles, fires first, falls back to second on parse-miss / infra-failure, records diff." The current implementation only picks profiles[0] (single-profile). This change adds the sequential first-success fallback per the AC, without taking a hard dependency on a multi-model scaffold step (deferred to v2 per epic #11).

## What Changes

- do_attempt_fix.run() iterates through profiles in order. For each, attempt the fix; on outcome in ('parse_miss', 'infra-failure') move to the next profile.
- Track which profile produced the final result in AttemptFixResult.profile_used.
- The carry-forward and runner behavior are unchanged for the single-profile case.
- Add a MoA test in tests/test_steps/test_do_attempt_fix.py: profile[0] returns 'parse_miss' (mapped to itself), profile[1] returns 'fixed' (mapped to 'success') -> result.outcome == 'success' and result.profile_used == profile[1].name.

## Capabilities

### Modified Capabilities
- `steps`: do_attempt_fix now supports a sequential MoA strategy (first-success across profiles).

## Impact

- src/gameplan/steps/do_attempt_fix.py
- src/gameplan/steps/_helpers/results.py (add `profile_used` field to AttemptFixResult)
- tests/test_steps/test_do_attempt_fix.py (add MoA test)
