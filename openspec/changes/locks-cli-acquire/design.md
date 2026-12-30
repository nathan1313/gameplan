## Context

`Lockfile` (`src/gameplan/core/lockfile.py`) is a thin wrapper around
`Path.write_text()` + `kill -0` staleness check. Its existing API
includes `acquire()` (with `kill -0`-based stale-detection) and
`wait_for_release(...)`. The `steal()` method is the missing
helper.

## Goals / Non-Goals

**Goals:**
- Wire `acquire`, `release`, `show` subcommands under `locks`.
- Add `Lockfile.steal()`.
- Test each subcommand.

**Non-Goals:**
- The `--on-lock` flag on `gameplan run` (separate change: `run-on-lock-flag`).
- Lock TTL semantics.
- Distributed locking.

## Decisions

### Decision: exit code 75 (`EX_TEMPFAIL`) for lock contention

BSD sysexits.h reserves 75 for "temporary failure, try again later"
which matches "lock held by another live process." Using a standard
code lets shell scripts `case` on it without parsing stderr.

### Decision: `steal()` is a separate method, not a flag on `acquire()`

The Python API gets a `steal()` method that unconditionally overwrites
the lockfile (after `kill -0` confirms the prior holder is dead — or
without that check, per the operator's explicit instruction). The
CLI `--steal` flag invokes this. Keeps the existing `acquire()`
semantics unchanged.

### Decision: lockfile path shape unchanged

```
~/.gameplan/locks/<project-with-slashes-as-double-dash>--autofix-<ticket>.lock
```

Stays the same as the existing `Lockfile.path` property.

## Risks / Trade-offs

- **`steal` can wipe out a real holder**: the operator typing `--steal`
  against a live PID silently takes over the lock. Mitigation:
  log the prior PID before overwriting.

## Open Questions

None.
