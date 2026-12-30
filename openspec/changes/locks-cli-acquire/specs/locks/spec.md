## Purpose

Capability covering the end-to-end lockfile contract that prevents
concurrent `gameplan run` invocations from corrupting the same
worktree. This change adds the CLI plumbing; the run-time
`--on-lock` policy on `gameplan run` is tracked in a sibling change
(`run-on-lock-flag`).

## ADDED Requirements

### Requirement: CLI lock acquisition

The system MUST provide `gameplan locks acquire` with the exact
project/ticket flags and lockfile path described in epic #1 AC #1.

#### Scenario: Acquire creates the lockfile with PID and ISO timestamp
- **WHEN** the operator runs `gameplan locks acquire --project example/project --ticket 573`
- **THEN** the system writes `~/.gameplan/locks/example--project--autofix-573.lock` containing the current PID and an ISO-8601 UTC timestamp, exits 0, and prints the lockfile path on stdout.

#### Scenario: Acquire fails when a live holder owns the lock
- **WHEN** another process currently holds the lockfile and the holder PID is alive (`kill -0` succeeds)
- **THEN** `gameplan locks acquire` exits non-zero with a clear error: `lock held by PID <pid>`. Exit code is 75 (`EX_TEMPFAIL`) per BSD sysexits.h so callers can distinguish from generic failures.

#### Scenario: Acquire overwrites a stale lock
- **WHEN** another process held the lockfile but the holder PID is dead (`kill -0` fails)
- **THEN** `gameplan locks acquire` writes the current process's PID + timestamp over the stale entry and exits 0, emitting an INFO log line indicating the stale lock was reclaimed.

#### Scenario: --steal flag forces overwrite
- **WHEN** the operator runs `gameplan locks acquire ... --steal` regardless of holder PID state
- **THEN** the system writes the current process's PID + timestamp over any existing entry and logs the prior PID (if any) at INFO level. The system uses `Lockfile.steal()`.

### Requirement: Lock visibility commands

The system MUST provide `release` and `show` subcommands for lock
visibility and cleanup.

#### Scenario: show prints holder info
- **WHEN** the operator runs `gameplan locks show <path>`
- **THEN** the system prints PID, ISO timestamp, age (in seconds), and a `STALE`/`LIVE` indicator based on `kill -0`.

#### Scenario: release removes the lock
- **WHEN** the operator runs `gameplan locks release <path>`
- **THEN** the system removes the lockfile and exits 0. If the holder PID does not match the caller's PID, the system prints a warning but still removes the file.

### Requirement: Existing tests keep passing

The change MUST NOT regress any existing `tests/test_lockfile.py` or `tests/test_cli.py` cases. New smoke tests cover the new subcommands.

#### Scenario: pytest baseline preserved
- **WHEN** `pytest` is run on the post-change tree
- **THEN** the result count is `>= 126 passed` (current baseline) with zero failures or errors. New tests add to the count.
