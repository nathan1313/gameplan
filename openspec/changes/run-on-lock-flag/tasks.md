## 1. argparse wiring

- [ ] 1.1 Add `--on-lock {fail,wait,steal}` to `run_p` (default `fail`). Add `--lock-poll-interval` (default 5.0) and `--lock-wait-deadline` (default 3600.0) for the `wait` mode.

## 2. cmd_run policy handler

- [ ] 2.1 In `cmd_run`, instantiate a `Lockfile(project, ticket_id)`.
- [ ] 2.2 Apply the policy:
  - `fail`: if `acquire(blocking=False)` returns False, exit 75.
  - `wait`: call `wait_for_release(poll_interval, deadline)`. On timeout, exit 75.
  - `steal`: call `steal()`. Log prior PID at INFO.
- [ ] 2.3 After successful acquire, the existing runner takes over and is responsible for release on completion.

## 3. Smoke tests

- [ ] 3.1 `tests/test_cli.py`: `test_run_on_lock_fail_default` — runs `gameplan run` against a held lock, asserts rc=75 and no worktree created.
- [ ] 3.2 `tests/test_cli.py`: `test_run_on_lock_steal_takes_over` — runs `gameplan run ... --on-lock steal`, asserts lockfile overwritten and execution proceeds.
- [ ] 3.3 `tests/test_cli.py`: `test_run_on_lock_wait_releases_after_timeout` — short `--lock-wait-deadline 2`, asserts rc=75 on a held lock.
- [ ] 3.4 `tests/test_cli.py`: `test_run_on_lock_wait_succeeds_when_lock_freed` — start a holder, sleep, then `wait` succeeds.

## 4. Validation

- [ ] 4.1 `pytest` — baseline 126+ passing.
- [ ] 4.2 `openspec validate run-on-lock-flag`.
