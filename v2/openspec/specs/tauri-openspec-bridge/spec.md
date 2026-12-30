# tauri-openspec-bridge Specification

## Purpose
How the v2 Tauri UI drives the OpenSpec workflow from a vendored
`@fission-ai/openspec` package — no system openspec dependency, exact
pin for deliberate upgrades, JSON-shaped Rust commands.

## Requirements

### Requirement: Vendored openspec CLI is the only path the UI uses

The UI MUST call `@fission-ai/openspec` via the bin vendored in
`v2/node_modules/.bin/openspec`. The UI MUST NOT spawn or shell out
to any other `openspec` binary.

#### Scenario: Vendored bin resolves

- **WHEN** the Tauri app starts
- **THEN** Rust resolves `v2/node_modules/.bin/openspec` from the app's
  resource directory (or the development equivalent) and uses that
  path for every subprocess invocation; no PATH lookup occurs

#### Scenario: System openspec is ignored

- **WHEN** the operator has a different `openspec` installed on PATH
  (e.g. at `/opt/homebrew/bin/openspec`)
- **THEN** the Tauri UI still calls the vendored version; the system
  binary is not invoked even if PATH includes it

### Requirement: Exact version pin with deliberate upgrades

`@fission-ai/openspec` MUST be pinned EXACTLY (no caret, no tilde) in
`v2/package.json`. Upgrades MUST be deliberate: the in-app Update
button (separate change) bumps the pin.

#### Scenario: pin format

- **WHEN** the v2 `package.json` is inspected
- **THEN** the `@fission-ai/openspec` version is an exact version
  string like `1.12.0`, not a range

### Requirement: Tauri commands expose the workflow surface as JSON

The system MUST provide Tauri commands returning typed JSON for: list
changes, list specs, get change status, create new change, read
artifact, write artifact, validate change, validate all, archive,
fetch instructions, current vendored version, latest npm version.

#### Scenario: listChanges returns the dashboard data

- **WHEN** the React dashboard calls `invoke("openspec_list_changes", {root})`
- **THEN** it receives an array of `{name, completedTasks, totalTasks,
  lastModified, status}` objects sorted recent-first

#### Scenario: getStatus returns the artifact checklist

- **WHEN** the React wizard calls `invoke("openspec_status",
  {changeName, root})`
- **THEN** it receives `{changeName, schemaName, artifactPaths,
  nextSteps, artifacts: [{id, status, missingDeps?}, ...],
  applyRequires, isPlanningComplete}` so the wizard can gate "next
  artifact" buttons

#### Scenario: writeArtifact persists the edited file

- **WHEN** the React wizard saves a proposal/spec/design/tasks edit
  via `invoke("openspec_write_artifact", {changeName, artifactPath,
  contents, root})`
- **THEN** the file at `<root>/openspec/changes/<change>/<artifactPath>`
  exists with the given contents and the JSON response is `ok`

#### Scenario: archive moves the change into archive/

- **WHEN** the React dashboard clicks Archive on a complete change
- **THEN** `invoke("openspec_archive", {changeName, root})` succeeds,
  `openspec/changes/<change>/` is moved under
  `openspec/changes/archive/`, and the long-lived spec file in
  `openspec/specs/<capability>/spec.md` reflects the new requirements

### Requirement: Subprocess failures surface as readable errors

Every Tauri command MUST return `Result<T, String>`; on non-zero exit
the captured stderr MUST be returned as the error string verbatim so
the React side can render it in the UI's status surface.

#### Scenario: validation failure shows the issue

- **WHEN** `validateChange` is invoked on a change with a malformed
  proposal (missing `## Why`)
- **THEN** the command returns an `Err` whose string contains the
  openspec validation message identifying the file and the missing
  section

### Requirement: Project root is operator-configurable

The Tauri commands MUST accept an explicit `root` argument (a
filesystem path to the OpenSpec project). When omitted, the commands
MUST fall back to the `OPENSPEC_PROJECT_ROOT` env var; when both are
absent, fall back to the Tauri app's current working directory.

#### Scenario: dashboard reads from a non-cwd project root

- **WHEN** the operator sets `OPENSPEC_PROJECT_ROOT=/path/to/their/repo`
  before launching the packaged app
- **THEN** every Tauri command resolves the vendored openspec against
  that path, not the app's cwd

### Requirement: Version inspection for the in-app Update button

The system MUST provide Tauri commands that return the vendored
`@fission-ai/openspec` version (from `node_modules/.../package.json`)
and the latest npm registry version for the same package, so the UI
can show "Update available" without leaving the app.

#### Scenario: current vs latest

- **WHEN** the React dashboard calls
  `invoke("openspec_current_version")` and
  `invoke("openspec_latest_version")`
- **THEN** both return semver strings; the dashboard renders a
  "Update available" badge when they differ
