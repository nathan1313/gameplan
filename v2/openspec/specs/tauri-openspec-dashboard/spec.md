# tauri-openspec-dashboard Specification

## Purpose
The dashboard route for the openspec workflow UI: how the operator
sees and starts changes.

## Requirements

### Requirement: Dashboard lists every active change

`/openspec` MUST render one row per active change returned by
`openspec_list_changes`, sorted recent-first. Each row shows the
change name, completed/total task count, last-modified relative time,
and a status pill derived from the row's `status` field.

#### Scenario: Multiple changes

- **WHEN** `openspec_list_changes` returns 3 changes
- **THEN** the dashboard renders 3 rows in the order returned
  (recent-first), each with name, progress, relative time, status
  pill, and a click target linking to /openspec/editor/<name>

#### Scenario: No changes

- **WHEN** `openspec_list_changes` returns an empty array
- **THEN** the dashboard renders an empty-state call-to-action:
  "No active changes. Create one to get started."

### Requirement: New Change form creates and navigates

The dashboard MUST provide a form with a required name input and an
optional goal input. Submitting calls `openspec_new_change` and
navigates to `/openspec/editor/<newName>` on success.

#### Scenario: Valid name

- **WHEN** the operator types "v3-foo" and clicks Create
- **THEN** `openspec_new_change({ name: "v3-foo" })` is invoked and
  on success the React app navigates to /openspec/editor/v3-foo

#### Scenario: Validation error

- **WHEN** the operator submits an empty name
- **THEN** the submit button is disabled; no invoke happens

#### Scenario: Server-side error

- **WHEN** `openspec_new_change` returns Err (e.g. name conflict)
- **THEN** the error message is rendered inline below the form
  (red text), no navigation occurs

### Requirement: Specs tab shows the long-lived capability catalog

The dashboard MUST provide a "Specs" tab that, when activated,
renders the `openspec_list_specs` result as a list of
`{name, requirements}` rows.

#### Scenario: Default view

- **WHEN** the dashboard mounts
- **THEN** the "Changes" tab is selected and the Specs tab is
  visible but inactive

#### Scenario: Switch to Specs

- **WHEN** the operator clicks the Specs tab
- **THEN** `openspec_list_specs` is called (or cached) and the
  capability catalog is rendered in place of the changes list

### Requirement: Dashboard shows vendored openspec version and update affordance

The dashboard MUST display the current vendored version
(`openspec_current_version`) and the latest available version
(`openspec_latest_version`). When they differ, the dashboard MUST
render an "Update available" badge.

#### Scenario: Same version

- **WHEN** both versions are equal
- **THEN** no badge is rendered

#### Scenario: Newer version available

- **WHEN** latestVersion > currentVersion (lexicographic string compare)
- **THEN** an "Update available" badge is rendered; the Update
  button calls into the change #61 implementation (this change does
  not need to implement the upgrade itself)

### Requirement: Project root is operator-controllable

The dashboard MUST show the current project root (resolved from
`OPENSPEC_PROJECT_ROOT` or app cwd). A future enhancement lets the
operator change it; this change only displays it.

#### Scenario: Display the resolved root

- **WHEN** the dashboard mounts
- **THEN** the project root path is shown in the dashboard header
