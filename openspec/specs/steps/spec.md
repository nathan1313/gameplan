# steps Specification

## Purpose
This spec delta covers the `do_create_pr` step's end-to-end integration.
The step itself is already implemented; this change ensures it is
actually invoked in a default plan and that the resulting `pr_url`
flows into the run record.

## Requirements

### Requirement: A default plan invokes do_create_pr end-to-end

The system MUST provide at least one default plan where the PR step
is NOT deferred. The plan's `pr` step MUST invoke `do_create_pr`.

#### Scenario: plans/example-default-createpr.yaml validates and runs
- **WHEN** the operator runs `gameplan plan validate example-default-createpr --plans-dir plans/`
- **THEN** the plan validates without errors. The `pr` step has `defer: false` (or omits the field, defaulting to false) and references `do_create_pr`.

#### Scenario: After a successful fix, do_create_pr produces a pr_url
- **WHEN** `do_create_pr` runs against a worktree with a real commit on the expected branch
- **THEN** the step calls `gh pr create` (via `src/gameplan/gh_ops.py`), captures the returned URL, and returns `CreatePrResult(outcome="fixed", pr_url=<url>, branch=<name>)`. The runner stores the pr_url in the SQLite run record's `pr_url` column.

#### Scenario: Empty diff is refused with skipped outcome
- **WHEN** `do_create_pr` runs against a worktree with no commits ahead of `origin/main`
- **THEN** the step returns `outcome="skipped"` with a clear summary (`empty diff on <branch>; refusing empty PR`). No `gh pr create` invocation.

### Requirement: pr_url flows into the run record

The runner's `_carry_forward` MUST already include `pr_url` (verified;
no change needed here). This requirement pins the contract so future
runner refactors don't drop it.

#### Scenario: pr_url appears in the SQLite run record
- **WHEN** the runner finishes a run that opened a PR
- **THEN** `SELECT pr_url FROM runs WHERE run_id = ?` returns the URL string. If no PR was opened, the column is NULL.

### Requirement: Integration test coverage

A new test MUST exercise the full `do_create_pr` path with a mocked
`gh_ops`, asserting the pr_url is captured.

#### Scenario: Mocked gh_ops returns a URL
- **WHEN** the test invokes the step with `gh_ops.push_branch` / `gh_ops.create_pr` mocks that return successfully with `https://github.com/example/project/pull/123`
- **THEN** the step returns `pr_url='https://github.com/example/project/pull/123'` and `outcome='fixed'`. The mocked `gh_ops` is asserted to have been called with the correct arguments.
