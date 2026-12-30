## Purpose

The spawn_run Tauri command. The /issues page calls this when the
operator clicks "Run" on a row.

## ADDED Requirements

### Requirement: spawn_run returns the run_id

`spawn_run(repo, issue_number, plan_name) -> Result<String, String>`
MUST spawn `gameplan run <plan> --project <repo> --issue <n>` as a
detached subprocess and return the run_id from stdout.

#### Scenario: spawn_run returns the run_id
- **WHEN** the React app invokes `invoke("spawn_run", {repo: "example/project", issueNumber: 122, planName: "example-default"})`
- **THEN** the Rust command spawns gameplan, parses the run_id, and returns it.
