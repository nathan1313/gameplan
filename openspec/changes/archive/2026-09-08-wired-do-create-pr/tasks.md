## 1. Plan file with non-deferred PR step

- [x] 1.1 Create `plans/example-default-createpr.yaml` mirroring `example-default.yaml` but with `defer: false` on the `pr` step.
- [x] 1.2 Add a header comment documenting the difference vs `example-default.yaml`.

## 2. Integration test

- [x] 2.1 Create `tests/test_steps/test_do_create_pr.py`.
- [x] 2.2 Mock `gh_ops.create_pr` and `gh_ops.push_branch` to return a canned URL.
- [x] 2.3 Test the happy path: real commit on branch -> `pr_url` populated, `outcome="fixed"`.
- [x] 2.4 Test the empty-diff guard: no commits ahead of main -> `outcome="skipped"`, mocks never called.

## 3. Validation

- [x] 3.1 `pytest` — baseline 125+ tests pass with the new ones added.
- [x] 3.2 `openspec validate wired-do-create-pr`.
