## Why

`do_create_pr` is implemented in `src/gameplan/steps/do_create_pr.py`
but the default plan (`plans/example-default.yaml`) sets `defer: true` on
the PR step, so it's never invoked. The epic's acceptance criterion
AC #6 ("do_create_pr calls `gh pr create` and returns StepResult
with `pr_url`") is therefore not exercised in any real run. The
runner needs to know that the PR step succeeded so downstream steps
(including operator notification) can reference the new URL.

## What Changes

- Add a non-deferred plan `plans/example-default-createpr.yaml` that
  executes `do_create_pr` after a successful `do_validate_fix`.
- The runner's _carry_forward already includes `pr_url` in the
  carry-forward keys (verified by line 293–297 of `runner.py`).
  No change needed there.
- Add an integration test that exercises the full path with a mocked
  `gh_ops.push_branch` / `gh_ops.create_pr`, asserting the pr_url
  flows into the runner's run record.

## Capabilities

### Modified Capabilities
- `steps`: `do_create_pr` is now exercised end-to-end in a default plan. No spec-level behavior change to the step itself, but the integration shape is documented.

## Impact

- `plans/example-default-createpr.yaml` (new — same shape as `example-default.yaml` minus `defer: true` on the PR step).
- `tests/test_steps/test_do_create_pr.py` (integration test with mocked `gh_ops`).
- Operator-facing: documented in the plan YAML header comment.
