# Proposal: v3-openspec-wizard

## Why

A change sits at /openspec/editor/:changeName as four artifacts:
`proposal.md`, `specs/<capability>/spec.md`, `design.md`, `tasks.md`.
The deps are explicit (`tasks` requires `specs` and `design`), and
the operator needs to walk them in order with the right amount of
help. This is the wizard.

## What Changes

- New route `/openspec/editor/:changeName` (replaces the placeholder
  in #59's App.tsx) rendering four artifact editors gated by the
  openspec status artifact deps.
- Top bar: change name, schema, "Validate" button, "Archive" button
  (only enabled when status.isPlanningComplete).
- Sidebar: artifact list with status icons (✓ done / · ready /
  × blocked). Clicking an artifact switches the editor; clicking a
  blocked artifact shows "waiting on <missing deps>".
- Artifact editors:
  - `proposal.md` and `design.md`: plain `<textarea>`.
  - `specs/<cap>/spec.md`: structured editor — capabilities name,
    sections for ## ADDED Requirements / ## MODIFIED Requirements /
    ## REMOVED Requirements. Each requirement has a name, body
    (system prompt-ish), and a list of WHEN/THEN scenarios.
  - `tasks.md`: structured checkbox editor.
- Auto-save on blur per artifact (debounced 500ms). A "Saved
  <relative time>" status appears after each save.
- "Validate" calls `openspec_validate` and shows the report
  (errors per file inline, warnings collapsible).
- "Archive" calls `openspec_archive` after a confirm dialog; on
  success navigates back to /openspec.

## Capabilities

- `tauri-openspec-wizard` (new): the React wizard surface.

## Impact

- `v2/src/routes/OpenSpecEditor.tsx` (new),
  `v2/src/routes/OpenSpecEditor.test.tsx`.
- `v2/src/components/ArtifactEditor.tsx` (generic plain-text editor
  with auto-save).
- `v2/src/components/SpecEditor.tsx` (structured capability editor).
- `v2/src/components/TasksEditor.tsx` (checkbox editor).
- App.tsx: replace the placeholder.

Closes #60.
