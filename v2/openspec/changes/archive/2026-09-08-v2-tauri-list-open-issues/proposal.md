## Why

Sub-ticket #44 (epic #12, parent #27). The /issues page (#43)
consumes list_open_issues. The React side is stubbed; this is the
Rust side. (Paired with #45 spawn_run.)

## What Changes

- v2/src-tauri/src/commands.rs: list_open_issues() -> Result<Vec<Issue>, String> Tauri command.
- Issue struct (Serialize/Deserialize).
- Reads issues via `gh issue list --json` for configured repos.
- Configured repos: read from `GAMEPLAN_REPOS` (comma-separated `owner/repo` list), defaulting to an empty list when unset.
- 1+ Rust unit test for the JSON parsing path.
