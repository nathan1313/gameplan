## Context

`do_create_pr` (`src/gameplan/steps/do_create_pr.py`) calls
`create_pr` / `push_branch` from `src/gameplan/gh_ops.py`. The step
already implements:

1. Empty-diff guard (returns `outcome="skipped"` if no commits ahead of main).
2. `validator_discovered_on_main` short-circuit (returns `outcome="fixed"` if validator confirmed the fix is on main — no PR needed).
3. `gh pr create` invocation with the branch and base.
4. Returns `CreatePrResult(outcome, summary, pr_url, branch)`.

The default plan defers the step:

```yaml
- id: pr
  step: do_create_pr
  profiles: []
  defer: true
```

A separate plan (`example-default-createpr`) lets operators opt in.

The runner's `_carry_forward` already includes `pr_url` in its
forwarded-keys list (`runner.py:293-297`). So once the step returns,
`pr_url` flows through automatically.

## Goals / Non-Goals

**Goals:**
- Provide a plan where the PR step actually runs.
- Integration test coverage with a mocked `gh_ops`.

**Non-Goals:**
- Auto-merge / draft-PR controls (separate ticket).
- Multi-PR batching (one PR per run is the v1 shape).
- Changing the step's internal logic.

## Decisions

### Decision: New plan file, not modifying the existing default

`plans/example-default.yaml` is the runnable default for the live pilot.
Adding `defer: false` to its PR step would force the PR step to
run in every pilot invocation. A separate plan
(`example-default-createpr`) lets operators opt in.

### Decision: Mocked gh_ops in the integration test

`tests/test_steps/test_do_create_pr.py` (new) uses stubs that
substitute for `gh_ops.create_pr` and `gh_ops.push_branch`. No real
GitHub network call. The mock covers the empty-diff guard so the
test asserts the short-circuit path doesn't call `gh_ops`.

## ASCII Sketch — execution flow

```
gameplan run example-default-createpr
  -> fetch_issue
       -> do_attempt_fix (coder writes commit)
       -> do_validate_fix (validator verifies)
       -> do_create_pr  <-- new: this step now actually runs
            -> git diff origin/main..HEAD  (empty check)
            -> gh pr create --base main --head <branch>
            -> pr_url captured
       -> SQLite: runs.pr_url updated
```

## Risks / Trade-offs

- **Real gh auth requirement**: a real run requires `gh auth status`
  to be OK. The integration test mocks this out; the live pilot will
  surface real-world auth issues as they happen.
- **gh API rate limiting**: not a concern for the v1 shape.

## Open Questions

None.
