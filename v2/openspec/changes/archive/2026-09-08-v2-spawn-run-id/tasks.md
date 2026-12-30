# Tasks: v2-spawn-run-id

## 1. Rust

- [x] 1.1 run_ids_for(project, ticket) helper: SELECT run_id FROM runs WHERE project=? AND ticket_id=?
- [x] 1.2 await_new_run(db, project, ticket, snapshot, deadline): 500ms poll, returns Some(run_id) or None
- [x] 1.3 spawn_run: snapshot before spawn, poll after, return real run_id or spawned: marker fallback
- [x] 1.4 Fix the stale code comment claiming run_id prints early on stdout

## 2. Rust tests

- [x] 2.1 await_new_run returns the new id when a writer thread inserts a matching row mid-poll
- [x] 2.2 await_new_run ignores pre-existing rows for the same (project, ticket)
- [x] 2.3 await_new_run returns None at deadline when no row appears (short deadline for test speed)
- [x] 2.4 await_new_run ignores rows for a different ticket

## 3. Verify

- [x] 3.1 cargo test green
- [x] 3.2 pnpm vitest run + pnpm build green (no TS changes expected)
