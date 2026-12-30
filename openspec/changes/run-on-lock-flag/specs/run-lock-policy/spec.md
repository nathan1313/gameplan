## Purpose

The `--on-lock` policy decision on `gameplan run`. Decides what to
do when the lockfile is held by another live process.

## ADDED Requirements

### Requirement: run command accepts --on-lock policy

The `gameplan run` command MUST accept `--on-lock {fail,wait,steal}`
with `fail` as the default.

#### Scenario: --on-lock fail (default) refuses on live holder
- **WHEN** the operator runs `gameplan run <plan> ...` while another live process holds the lock
- **THEN** the system exits non-zero (exit code 75) with a clear error message. No worktree is created, no profile is loaded.

#### Scenario: --on-lock wait polls until the lock is released
- **WHEN** the operator runs `gameplan run <plan> ... --on-lock wait` while another process holds the lock
- **THEN** the system polls every `--lock-poll-interval` seconds (default 5) until either the lock is released or `--lock-wait-deadline` seconds (default 3600) expires. The poll interval and deadline are CLI-configurable.

#### Scenario: --on-lock steal overwrites a live lock
- **WHEN** the operator runs `gameplan run <plan> ... --on-lock steal`
- **THEN** the system overwrites the existing lockfile with the current process's PID and proceeds. An INFO log line records that the prior lock was stolen.

### Requirement: Existing tests keep passing

The change MUST NOT regress any existing `tests/test_lockfile.py` or `tests/test_cli.py` cases. New smoke tests cover each `--on-lock` variant.

#### Scenario: pytest baseline preserved
- **WHEN** `pytest` is run on the post-change tree
- **THEN** the result count is `>= 126 passed` (current baseline) with zero failures or errors. New tests add to the count.
