# tauri-openspec-update Specification

## Purpose
The in-app upgrade path for the vendored openspec package.

## Requirements

### Requirement: Backend command bumps the exact pin

The system MUST provide a Tauri command
`openspec_update_to(version: String)` that runs
`pnpm add @fission-ai/openspec@<version> --save-exact` inside the
v2 directory and returns the new current version (parsed from
`node_modules/@fission-ai/openspec/package.json` after the install).

#### Scenario: Successful upgrade

- **WHEN** the operator calls `openspec_update_to("1.13.0")` and the
  vendored 1.12.0 is currently installed
- **THEN** `pnpm add @fission-ai/openspec@1.13.0 --save-exact` runs,
  the package.json pin becomes `1.13.0`, and the command returns
  `"1.13.0"`

#### Scenario: Pnpm not found

- **WHEN** `pnpm` is not on PATH or the v2 directory's pnpm
  invocation fails
- **THEN** the command returns `Err(<pnam stderr>)` and the existing
  pin is unchanged

### Requirement: Version validation

`openspec_update_to` MUST validate the requested version as semver
and reject empty / non-semver strings without spawning pnpm.

#### Scenario: Empty or invalid

- **WHEN** `openspec_update_to("")` or `openspec_update_to("not-semver")`
- **THEN** the command returns `Err("invalid version: ...")` without
  invoking pnpm

### Requirement: UI button is enabled only when an update is available

The dashboard Update button MUST be disabled when
`latestVersion === currentVersion`. When enabled, clicking it opens
a confirm dialog showing the target version; on confirm, the
command runs and the dashboard reloads.

#### Scenario: Click Update with a new version available

- **WHEN** latestVersion ("1.13.0") differs from currentVersion ("1.12.0")
  and the operator clicks Update and confirms
- **THEN** `openspec_update_to("1.13.0")` runs; on success the
  dashboard reloads and the badge disappears; on failure an inline
  error appears below the button

#### Scenario: Click Update with versions matching

- **WHEN** latestVersion === currentVersion
- **THEN** the Update button is disabled (badge is hidden)
