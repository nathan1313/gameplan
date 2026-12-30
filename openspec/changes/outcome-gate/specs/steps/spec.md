## Purpose

Delta to the `steps` capability: pin the mapping between hermes
outcomes and step-result outcomes. Hermes returns one of a fixed set
of outcome strings; each step normalizes them into the step-result
vocabulary the runner expects.

## ADDED Requirements

### Requirement: do_attempt_fix maps hermes outcomes to step outcomes

`do_attempt_fix` MUST map hermes outcomes to `AttemptFixResult.outcome` as follows:

| hermes outcome   | step outcome            |
|------------------|-------------------------|
| `fixed`          | `success`               |
| `already-fixed`  | `discovered-on-main`    |
| `cannot-fix`     | `cannot-fix`            |
| `needs-human`    | `needs-human`           |
| `infra-failure`  | `infra-failure`         |
| anything else    | passthrough (raw value) |

#### Scenario: fixed becomes success
- **WHEN** the hermes parser returns `outcome="fixed"`
- **THEN** `AttemptFixResult.outcome == "success"`. The runner treats this as a successful step that advances the pipeline.

#### Scenario: already-fixed becomes discovered-on-main
- **WHEN** the hermes parser returns `outcome="already-fixed"`
- **THEN** `AttemptFixResult.outcome == "discovered-on-main"`. `is_on_main` is True. The runner does NOT retry — the fix is on main.

#### Scenario: cannot-fix does not retry
- **WHEN** the hermes parser returns `outcome="cannot-fix"`
- **THEN** `AttemptFixResult.outcome == "cannot-fix"`. The runner's retry policy MUST NOT re-invoke `do_attempt_fix` on this outcome (the existing RETRYABLE_FAILURE tuple at `runner.py:47` is `("infra_failure", "parse_miss")` — `cannot-fix` is not in it; pin this contract).

#### Scenario: needs-human halts
- **WHEN** the hermes parser returns `outcome="needs-human"` (or `needs_human`)
- **THEN** `AttemptFixResult.outcome == "needs-human"`. The runner halts the run and surfaces the summary.

### Requirement: do_validate_fix maps hermes outcomes

`do_validate_fix` MUST map hermes outcomes as follows:

| hermes outcome   | step outcome    |
|------------------|-----------------|
| `verified`       | `success`       |
| `rejected`       | `rejected`      |
| anything else    | passthrough     |

#### Scenario: verified becomes success
- **WHEN** hermes returns `outcome="verified"`
- **THEN** `ValidateFixResult.outcome == "success"`. The runner advances to `do_run_tests` (or `do_create_pr`).

#### Scenario: rejected does not retry
- **WHEN** hermes returns `outcome="rejected"`
- **THEN** `ValidateFixResult.outcome == "rejected"`. The runner routes to the reframe/retry policy (existing behavior).

### Requirement: Mapping is testable

Each mapping rule MUST be covered by a unit test that stubs the
hermes result and asserts the step's returned outcome.

#### Scenario: parametric test covers each hermes outcome
- **WHEN** the test fixture iterates over the hermes-outcome -> step-outcome table
- **THEN** each row passes. The test fails immediately if any rule diverges from the table.
