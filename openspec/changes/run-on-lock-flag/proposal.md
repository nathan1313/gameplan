## Why

The CLI lock subcommands (`locks acquire/release/show`) ship in
sibling change `locks-cli-acquire`. This change adds the policy
flag on `gameplan run` that decides what to do when the lock is
already held: fail (default), wait, or steal.

The `--on-lock` decision is genuinely independent from the
subcommand plumbing — different argparse group on `run_p`, separate
test surface (no subprocess holder needed for unit-level assertions),
different code paths in the runner.

## What Changes

- Add `--on-lock {fail,wait,steal}` to `gameplan run` (default `fail`).
- Add `--lock-poll-interval` (default 5s) and `--lock-wait-deadline` (default 3600s) for the `wait` mode.
- Wire the policy in `cmd_run`: instantiate `Lockfile`, apply the policy, hand off to the runner on success.
- Smoke tests in `tests/test_cli.py` covering each `--on-lock` variant.

## Capabilities

### New Capabilities
- `run-lock-policy`: the `--on-lock` policy decision on `gameplan run`. Distinct from the `locks` capability (which covers the underlying lockfile feature set and CLI subcommands).

### Modified Capabilities
- (none)

## Impact

- `src/gameplan/cli.py` (new flags on `run_p` + handler logic in `cmd_run`).
- `tests/test_cli.py` (smoke tests).
- No change to `src/gameplan/core/lockfile.py` (uses existing `acquire`, `wait_for_release`).
