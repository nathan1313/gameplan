# Proposal: v2-spawn-run-id

## Why

The issue browser's Run button reports `started: spawned:repo:issue`
— a synthetic marker, not a run_id. The operator can't click through
to the run they just launched, and the code comment claiming
"gameplan prints run_id= early" is wrong: v1's cli.py prints the
run_id line only after the run completes (cli.py:141), so parsing
the child's stdout can never work for a just-spawned run.

## What Changes

- `spawn_run` snapshots the existing run_ids for (project, ticket)
  from the runs table BEFORE spawning, spawns detached as today,
  then polls the same SQLite DB (500ms interval, 15s deadline) for
  a run row whose run_id is not in the snapshot. Returns the real
  run_id on success.
- If the deadline passes (gameplan not on PATH, slow plan load,
  lock wait), returns the `spawned:repo:issue` marker as today —
  the Runs page auto-refresh still surfaces the run.
- No v1 CLI changes. No protocol changes: the command already
  returns a string; it now returns a real run_id in the common case.

## Capabilities

- `tauri-issue-commands` (existing, MODIFIED): spawn_run's return
  contract changes from synthetic marker to real run_id.

## Impact

- `v2/src-tauri/src/commands.rs` only. The React side
  (IssueRow.tsx) already displays whatever string comes back.

Closes #55.
