## Context

The `Lockfile` API already supports the three policies via three
methods:

```
acquire(timeout=None, *, blocking=False) -> bool   # blocking mode = wait
wait_for_release(poll_interval=5.0, deadline=3600.0) -> bool   # for `wait`
steal() -> None                                     # for `steal`
```

This change wires those methods into the CLI policy flag. The Python
API is unchanged.

## Goals / Non-Goals

**Goals:**
- `--on-lock {fail,wait,steal}` on `gameplan run`.
- Configurable poll interval and wait deadline.
- Smoke tests for each variant.

**Non-Goals:**
- Holding the lock across the full `run` lifecycle (the runner
  takes over after the CLI acquires).
- Distributed locking.
- Lock TTL.

## Decisions

### Decision: `--on-lock` defaults to `fail`

A runaway `gameplan run` that hangs on a dead-but-stale lockfile is
worse than one that exits non-zero and tells the operator to retry.
`wait` is opt-in.

### Decision: poll interval and wait deadline are CLI-configurable

```
gameplan run ... --on-lock wait --lock-poll-interval 5 --lock-wait-deadline 3600
```

Defaults match the Python API defaults. Configurable deadlines make
the wait behavior testable in CI (short deadlines) without code
changes.

### Decision: exit code 75 (`EX_TEMPFAIL`) for lock contention

Same code as the `locks acquire` subcommand (`locks-cli-acquire`
change). Consistent failure signaling across all lock-contention
paths.

## Risks / Trade-offs

- **`steal` can wipe out a real holder**: an operator typing
  `--on-lock steal` against a live PID silently takes over the lock.
  Mitigation: log the prior PID before overwriting.
- **`kill -0` race**: between the staleness check and the write,
  the prior holder could fork. Acceptable for a single-operator tool.

## Open Questions

None.
