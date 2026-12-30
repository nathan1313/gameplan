## Purpose

Delta to the `steps` capability: do_attempt_fix records the unified
diff between origin/main and the resulting branch in
`AttemptFixResult.diff`. The runner carries the diff forward so
do_validate_fix can review it.

## ADDED Requirements

### Requirement: AttemptFixResult carries a diff field

`AttemptFixResult` MUST have a `diff: str = ""` field. The field is
populated by do_attempt_fix after a successful attempt (fixed or
already-fixed).

#### Scenario: successful fix populates a non-empty diff
- **WHEN** do_attempt_fix produces a real commit on the named branch
- **THEN** `AttemptFixResult.diff` is a non-empty unified diff between `origin/main` and the resulting branch. The diff is at most 8000 chars (truncated with a "[truncated]" marker if longer).

#### Scenario: already-fixed produces an empty diff
- **WHEN** do_attempt_fix returns `is_on_main=True` (the work is already on origin/main)
- **THEN** `AttemptFixResult.diff == ""`.

#### Scenario: MoA fallback populates the diff
- **WHEN** do_attempt_fix falls through to a second profile and that profile returns a real fix
- **THEN** `AttemptFixResult.diff` reflects the second profile's branch, not the first.

### Requirement: runner carries diff forward

`_carry_forward` in src/gameplan/runner.py MUST include `diff` so
subsequent steps (do_validate_fix) can read it from the prior
result.

#### Scenario: runner carries the diff to the next step
- **WHEN** the runner finishes a step whose result has `diff` set
- **THEN** the next step's state dict contains `diff` (read via the existing carry-forward mechanism).
