# Proposal: v3-openspec-dashboard

## Why

The openspec workflow lives in `openspec/changes/`. The operator
needs a single screen to scan the workflow state and start a new
change without typing CLI commands. The Rust bridge (#58) is in
place; this surface consumes it.

## What Changes

- New route `/openspec` rendering the dashboard:
  - Top bar: project root path, current vendored openspec version,
    "Update available" badge when `currentVersion !== latestVersion`,
    "Update" button (separate change #61).
  - Left column: changes list, one card per change showing name,
    progress (completedTasks / totalTasks), lastModified as relative
    time, status pill, link to /openspec/editor/:changeName.
  - Right column: New Change form (name, optional goal). Submit
    calls `newChange({ name, goal })` and navigates to the editor.
  - Tab: "Specs" — listSpecs() result with requirement counts.
- Nav bar entry added in #62.

## Capabilities

- `tauri-openspec-dashboard` (new): the React dashboard route
  consuming the bridge commands.

## Impact

- `v2/src/routes/OpenSpec.tsx` (new), `v2/src/routes/OpenSpec.test.tsx`.
- `v2/src/lib/openspecLoader.ts` (new): thin async-data wrapper with
  refresh / project-root context for the dashboard.

Closes #59.
