# Design: v3-openspec-update

## Context

The vendored bin is a Node script. To bump the package, the
operator (or our backend) needs to run `pnpm add ... --save-exact`
in the v2 directory. That's a write to v2/package.json (which is
already tracked in git) plus a rewrite of v2/node_modules. The
Tauri app already has access to the filesystem; we just need a
subprocess that runs the right command in the right cwd.

## Goals

- One Rust command, one React click. No CLI interaction.
- Pin stays exact. No caret, no tilde — the version knob is the
  operator's lever.

## Decisions

- **Spawn pnpm directly from Rust** (not a Node helper). The dev
  workflow already assumes `pnpm` on PATH; Tauri dev / packaged
  builds require it too. We accept the same dependency as the dev
  build.
- **Cwd is the v2 directory**, resolved via `CARGO_MANIFEST_DIR`
  sibling (`v2/../v2`). For the dev workflow this is `…/gameplan/v2`.
  Packaged builds resolve the bundled workspace path.
- **No in-process cache**: every call to `openspec_update_to` is the
  one source of truth. The dashboard's `loadDashboard()` call after
  success picks up the new version from the next `currentVersion`
  invocation.
- **No automatic reload of the vendored bin in the running app.**
  The new openspec module is loaded at Rust startup; upgrading the
  package on disk doesn't change what's in memory. The operator
  restarts the Tauri app to pick up the new bin. The dialog says so.

## Risks

- pnpm writes to node_modules which is git-ignored but tracked by
  pnpm; if the operator commits `v2/package.json` without
  reinstalling, the next dev session breaks. Documented in the
  confirm dialog ("commit v2/package.json after the upgrade").
