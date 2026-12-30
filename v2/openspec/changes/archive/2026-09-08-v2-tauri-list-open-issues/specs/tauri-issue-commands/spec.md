## Purpose

Tauri-side issue commands. The list_open_issues and spawn_run
commands (two separate Tauri commands; tracked under separate
OpenSpec changes v2-tauri-list-open-issues and v2-tauri-spawn-run
but documented here together for the capability).

## ADDED Requirements

### Requirement: list_open_issues returns all open issues across configured repos

The system MUST expose `list_open_issues() -> Result<Vec<Issue>, String>`
as a Tauri command.

#### Scenario: list_open_issues returns one Issue per open issue
- **WHEN** the React app invokes `invoke("list_open_issues")`
- **THEN** the Rust command returns the union of open issues across all configured repos, sorted by updated_at desc.

### Requirement: spawn_run fires a detached gameplan run

The system MUST expose `spawn_run(repo, issue_number, plan_name) -> Result<String, String>`.
The Rust command spawns `gameplan run <plan> --project <repo> --issue <n>` as a detached subprocess and returns the run_id.

#### Scenario: spawn_run returns the run_id
- **WHEN** the React app invokes `invoke("spawn_run", {repo: "example/project", issueNumber: 122, planName: "example-default"})`
- **THEN** the Rust command spawns gameplan run, parses the run_id from stdout, and returns it.
