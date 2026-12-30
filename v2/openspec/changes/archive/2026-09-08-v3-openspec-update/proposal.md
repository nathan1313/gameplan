# Proposal: v3-openspec-update

## Why

The dashboard already shows "Update available: <version>" but the
button is disabled (#59 stubbed it). Operators need an in-app path
to bump the vendored openspec — every manual `pnpm add` cycle is a
chance for the operator to forget `node_modules/.bin` resolution or
screw up the exact pin.

## What Changes

- New Rust Tauri command `openspec_update_to(version)` that runs
  `pnpm add @fission-ai/openspec@<version> --save-exact` from the
  v2 directory, returns the new current version on success.
- React Update button: confirm dialog → in-flight spinner → reload
  dashboard. On failure, inline error with stderr.
- The button keeps its current behavior (disabled while no update
  available) but now actually does something when clicked.

## Capabilities

- `tauri-openspec-update` (new): the Tauri command and the React
  button wiring.

## Impact

- `v2/src-tauri/src/openspec.rs`: new `openspec_update_to` command.
- `v2/src/routes/OpenSpec.tsx`: enable the existing Update button.

Closes #61.
