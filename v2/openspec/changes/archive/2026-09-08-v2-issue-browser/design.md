## Decisions

### Decision: stub the loader (Tauri commands deferred)

The Rust list_open_issues + spawn_run commands are a paired
sub-ticket (not yet filed). For v2.7.3 the React side ships with
a hardcoded list of mock issues, so the UI is testable and
demonstrable before the Rust side lands. Swapping in the real
Tauri call is a one-line change when the commands ship.

### Decision: row-per-issue layout, plan dropdown per row

Each row has its own plan dropdown (rather than a global "selected
plan" + per-row Run button). This matches the operator workflow
where plan choice varies by issue (a docs ticket uses example-default;
an iOS ticket might use example-default-createpr).
