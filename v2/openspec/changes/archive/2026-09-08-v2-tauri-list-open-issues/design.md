## Decisions

### Decision: gh CLI subprocess for issue data

`gh issue list --json` returns structured data. Wrapping it in a
Tauri command keeps the Rust side thin (no API client library).

### Decision: spawn_run is detached

`start_new_session=True` (or `setsid` on POSIX) so the gameplan
run outlives the Tauri webview. The Tauri shell is a viewer, not
a runner.
