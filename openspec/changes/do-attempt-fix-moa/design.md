## Context

The hermes-call LOGIC stays the same; the wrapping is what changes.
This change adds the "fire first, fall back on specific failures"
behavior the epic body requires.

## Goals / Non-Goals

**Goals:**
- Sequential first-success MoA strategy for do_attempt_fix.
- profile_used recorded in AttemptFixResult.

**Non-Goals:**
- MoA consensus strategies (best-of-n, majority) — only sequential first-success.
- The multi-model scaffold step (deferred to v2 per epic #11).
- Any change to do_validate_fix or do_run_tests.

## Decisions

### Decision: failure set is {parse_miss, infra-failure}

`parse_miss` and `infra-failure` are the two outcomes the runner
already considers retryable. A `cannot-fix` from profile[0] is a
deliberate signal from the model; we should not retry with a
different model that may produce a different verdict.

### Decision: profile_used is a string field on AttemptFixResult

Adding a field rather than overloading `summary`. The field is
optional (default "") so existing tests that don't care about it
keep working.

## ASCII Sketch — MoA flow

```
profiles = [example-coder, example-coder-k25]
attempt_fix(profiles, state):
  for profile in profiles:
    hermes_result = run_hermes(profile, ...)
    outcome = _map_outcome(hermes_result.outcome)
    if outcome in {"parse_miss", "infra-failure"} and not last_profile:
      continue  # try next profile
    return AttemptFixResult(outcome, ..., profile_used=profile.name)
```

## Risks / Trade-offs

- **Cost**: iterating profiles multiplies hermes cost. For a 2-profile
  run, worst case is 2x the cost. The plan's `budget_usd` is per-profile,
  not per-run — operators should configure budgets accordingly.
- **Latency**: sequential MoA is slow. Parallel MoA is deferred to v2.
