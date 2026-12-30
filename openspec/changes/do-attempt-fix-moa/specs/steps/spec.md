## Purpose

Delta to the `steps` capability: do_attempt_fix gains a sequential
Mixture-of-Agents strategy. When multiple profiles are configured,
the step fires them in order and falls back on specific failure
outcomes (parse-miss, infra-failure).

## ADDED Requirements

### Requirement: do_attempt_fix supports multi-profile fallback

`do_attempt_fix.run()` MUST iterate through `profiles` in order.
For each profile, the step MUST attempt the fix. The step MUST
move to the next profile if and only if the current attempt's
hermes outcome is one of: `parse_miss`, `infra-failure`, or
`discovered-on-main` is False with a `cannot-fix` signal. (The
exact failure set is open; the test pins the canonical set.)

#### Scenario: parse_miss on profile[0] falls through to profile[1]
- **WHEN** `do_attempt_fix` is invoked with two profiles, and the first attempt's hermes outcome is `parse_miss`
- **THEN** the step retries with profile[1]. If profile[1] returns `fixed`, the step returns `AttemptFixResult(outcome="success", profile_used=profile[1].name)`.

#### Scenario: cannot-fix on profile[0] does NOT fall through
- **WHEN** `do_attempt_fix` is invoked with two profiles, and the first attempt's hermes outcome is `cannot-fix`
- **THEN** the step does NOT retry with profile[1]. It returns `AttemptFixResult(outcome="cannot-fix", profile_used=profile[0].name)`.

#### Scenario: single profile unchanged
- **WHEN** `do_attempt_fix` is invoked with one profile
- **THEN** the step behaves exactly as before (no MoA iteration). The existing single-profile tests continue to pass.

### Requirement: profile_used is recorded

`AttemptFixResult` MUST have a `profile_used` field that records
the name of the profile that produced the final outcome.

#### Scenario: profile_used set on every run
- **WHEN** the step completes
- **THEN** `AttemptFixResult.profile_used` is the name of the profile that produced the result. For single-profile runs, it is `profiles[0].name`. For multi-profile runs after a fallback, it is the name of the fallback profile.
