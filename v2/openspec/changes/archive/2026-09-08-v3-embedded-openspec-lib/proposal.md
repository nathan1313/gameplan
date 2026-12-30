# Proposal: v3-embedded-openspec-lib

## Why

The gameplan UI needs to drive the OpenSpec workflow end-to-end without
depending on a globally-installed `openspec` binary. The operator may
already have a different openspec installed system-wide for other
projects, and we must not interfere with that.

## What Changes

- `@fission-ai/openspec@1.12.0` pinned EXACTLY in `v2/package.json` (no
  caret). Vendored into `v2/node_modules` by pnpm.
- New TypeScript module `v2/src/lib/openspec.ts` exposing the workflow
  surface as plain functions that return typed data:
    - `listChanges(root)`, `listSpecs(root)`
    - `getStatus(changeName, root)`
    - `newChange(name, opts, root)`
    - `readArtifact(changeName, artifactPath, root)`
    - `writeArtifact(changeName, artifactPath, contents, root)`
    - `validateChange(changeName, root)`, `validateAll(root)`
    - `archive(changeName, root)`
    - `instructions(artifactId, changeName, root)`
    - `currentVersion()` and `latestVersion()` for the in-app Update button
- The module spawns `node_modules/.bin/openspec` from the Tauri webview
  via Tauri's `invoke` (NOT directly — Rust owns the subprocess per
  gameplan's existing pattern), captures stdout, parses JSON. Never
  shells out to a system PATH lookup.
- New Tauri commands in `commands.rs` wrapping every function, with
  `OPENSPEC_PROJECT_ROOT` env var (default: Tauri app cwd) controlling
  where the vendored CLI runs against.

## Capabilities

- `tauri-openspec-bridge` (new): Rust Tauri commands wrapping the
  embedded `@fission-ai/openspec` CLI.

## Impact

- `v2/package.json` (dep add), `v2/src/lib/openspec.ts` (new),
  `v2/src-tauri/src/commands.rs` (new commands),
  `v2/src-tauri/src/main.rs` (register).

Closes #58.
