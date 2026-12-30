## Why

`Lockfile` (`src/gameplan/core/lockfile.py`) already implements
acquire/release/wait/stale-detection. The CLI exposes only `gameplan
locks list` and `gameplan locks clean`. Operators must hand-write
`~/.gameplan/locks/<project>--autofix-<ticket>.lock` files to use
the executor — defeating the purpose of the abstraction. Epic #1
AC #1 requires a single-command acquire path.

The `--on-lock {fail,wait,steal}` policy on `gameplan run` is a
related but distinct change (run-time flag, separate argparse group,
different test surface). It is tracked in a sibling OpenSpec change
(`run-on-lock-flag`).

## What Changes

- Add `gameplan locks acquire --project X --ticket N [--steal]` subcommand.
- Add `gameplan locks release <lockfile>` and `gameplan locks show <lockfile>`.
- Add `Lockfile.steal()` helper to overwrite a stale lock.
- CLI smoke tests in `tests/test_cli.py`.

## Capabilities

### New Capabilities
- `locks`: the lockfile feature set including CLI plumbing (acquire/release/show). The `--on-lock` policy on `gameplan run` lives in a sibling change.

### Modified Capabilities
- (none)

## Impact

- `src/gameplan/cli.py` (subcommand handlers + argparse wiring).
- `src/gameplan/core/lockfile.py` (new `steal()` method).
- `tests/test_cli.py` (smoke tests).
