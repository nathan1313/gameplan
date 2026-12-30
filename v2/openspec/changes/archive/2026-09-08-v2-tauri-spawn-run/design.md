## Decisions

### Decision: detached subprocess

Use std::os::unix::process::CommandExt::pre_exec with setsid, or
start_new_session=True (the latter is cross-platform). The gameplan
run must outlive the Tauri webview.

### Decision: parse run_id from stdout

gameplan's CLI prints `run_id=...` on success. Capture stdout and
regex-extract.
