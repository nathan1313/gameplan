# Design: v3-embedded-openspec-lib

## Context

The openspec package's command classes (ListCommand, ShowCommand,
ValidateCommand, ArchiveCommand, etc.) all `console.log` their output
rather than returning typed structures — they were built for the CLI
surface, not for programmatic use. Two reasonable import strategies:

1. **Deep imports** of the underlying core functions
   (`getTaskProgressForChange`, validators, archive flow, etc.) and
   reimplementing JSON output formats. Risks: every openspec release
   can rename or restructure internals; we'd be forking the contract.
2. **Subprocess the vendored bin**, capture stdout, parse JSON. Risks:
   spawn overhead per call. Mitigation: sub-100ms spawn times for
   a Node CLI are fine for a human-driven wizard; polling is
   debounced client-side.

We pick (2). It's the same shape gameplan already uses for the
`gameplan` CLI: Rust owns the subprocess, the webview only sees typed
JSON. The vendored bin makes "embedded" literal: nothing on the
operator's system PATH is consulted.

## Goals

- Every workflow operation is a single Rust `#[tauri::command]`.
- Outputs are typed JSON the React side renders directly.
- Exact pin, no auto-updates, in-app Update button ships separately.

## Decisions

- **Vendored bin resolution**: Rust uses Tauri's resource directory
  in production builds; for `pnpm tauri dev` it uses
  `<workspace>/v2/node_modules/.bin/openspec` resolved relative to
  the Tauri crate's `CARGO_MANIFEST_DIR`. No PATH lookup, ever.
- **Single `resolve_openspec_bin()` helper** in `commands.rs` mirrors
  the `gameplan_bin()` pattern. `OPENSPEC_BIN` env override first for
  tests.
- **Per-command JSON parse**: each command captures stdout, attempts
  `serde_json::from_str`, and returns the parsed value. On parse
  failure (the CLI was run with non-`--json` somehow), fall back to
  returning the raw stdout as a string error so the UI can render it.
- **PROJECT_ROOT precedence**: explicit `root` arg >
  `OPENSPEC_PROJECT_ROOT` env > app cwd. Tauri commands validate the
  root exists; if not, error before spawning.
- **npm registry call for `latestVersion`**: a tiny Rust HTTP GET to
  `https://registry.npmjs.org/@fission-ai/openspec/latest` (no auth,
  public registry). Timeout 5s. Cache result for 60s in
  `Arc<Mutex<...>>` to avoid hammering when the dashboard re-renders.

## Risks

- Vendored bin is a Node script; on Windows the spawn is
  `node_modules/.bin/openspec.cmd`. Out of scope for v3 (macOS-only
  packaging today), but the resolver should be a single point to
  swap when packaging ships.
- The vendored bin may print the "Note: OpenSpec collects anonymous
  usage stats" line on first run. Setting `OPENSPEC_TELEMETRY=0` in
  the spawn env suppresses it; tests rely on this.
