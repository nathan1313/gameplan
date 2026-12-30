# Design: v2-spawn-run-id

## Context

The original implementation assumed `gameplan run` prints
`run_id=<hex>` early on stdout and the parent could read it and
return. Two facts kill that: (1) v1 prints the run_id line only
after the whole run finishes (cli.py:141) — waiting for it would
block the Tauri invoke for the run's full lifetime; (2) the process
is deliberately detached (setsid) so it survives the UI.

The run row, however, appears in SQLite within the first second or
so: the v1 runner inserts it (status='running') before any model
calls. The DB is already the UI's source of truth for runs — poll
it.

## Goals

- Real run_id back to the issue row in the common case.
- Bounded wait: the invoke must never hang the UI.
- No changes to v1.

## Decisions

- **Snapshot-then-diff, not timestamp comparison.** Before
  spawning, collect existing run_ids for (project, ticket). Poll
  for an id not in the snapshot. This sidesteps started_at format
  questions (v1 writes datetime.isoformat()) and clock-skew
  edge cases entirely.
- **500ms × 30 = 15s deadline.** Plan load + profile load + lock
  acquisition is normally < 2s. 15s covers a cold venv without
  feeling hung; the fallback marker keeps behavior identical to
  today when the deadline passes.
- **Poll loop factored into `await_new_run(...)`** taking the db
  path, project, ticket, snapshot, and deadline — so the unit test
  can exercise it against a tempfile DB with a writer thread,
  without spawning gameplan.

## Risks

- Two runs spawned for the same issue in the same 15s window could
  cross-attribute run_ids. Single-operator tool; accepted.
