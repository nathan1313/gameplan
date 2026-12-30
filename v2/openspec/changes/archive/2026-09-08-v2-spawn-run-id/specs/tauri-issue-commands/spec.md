## Purpose

How the v2 UI lists open issues and launches gameplan runs against
them. (MODIFIED delta: spawn_run's return value.)

## MODIFIED Requirements

### Requirement: spawn_run returns the run_id

When `spawn_run` launches `gameplan run`, the system MUST return
the run_id of the newly created run row by polling the runs table
(same DB as `list_runs`) for a row matching (project, ticket_id)
whose run_id did not exist immediately before the spawn — polling
at 500ms intervals for up to 15 seconds. If no new row appears
within the deadline, the system MUST fall back to returning the
`spawned:<repo>:<issue>` marker so the UI call never hangs.

#### Scenario: spawn_run returns the run_id

- **WHEN** the operator clicks Run on issue #122 with plan
  example-default and gameplan creates its run row within 15 seconds
- **THEN** spawn_run returns that row's run_id and the issue row
  can display / link the real run

#### Scenario: gameplan binary missing or slow to start

- **WHEN** the spawned process fails to create a run row within 15
  seconds (missing binary, plan-load error, lock wait)
- **THEN** spawn_run returns the `spawned:<repo>:<issue>` marker
  and the Runs page's auto-refresh still surfaces the run later

#### Scenario: Prior runs for the same issue exist

- **WHEN** issue #122 already has three historical run rows and a
  new run is spawned for it
- **THEN** the poll matches only a run_id created after the spawn,
  never one of the three historical ids
