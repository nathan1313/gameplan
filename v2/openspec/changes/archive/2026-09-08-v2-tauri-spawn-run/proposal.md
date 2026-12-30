## Why

Sub-ticket #45 (epic #12, parent #27). The /issues page (#43) "Run"
button calls spawn_run. The React side is stubbed; this is the
Rust side. (Paired with #44 list_open_issues.)

## What Changes

- v2/src-tauri/src/commands.rs: spawn_run(repo, issue_number, plan_name) -> Result<String, String>.
- Spawns gameplan run as a detached subprocess.
- Returns the run_id parsed from gameplan's stdout.
- 1+ Rust unit test.
