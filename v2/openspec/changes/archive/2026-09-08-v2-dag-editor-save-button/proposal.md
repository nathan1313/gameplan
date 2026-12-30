## Why

Sub-ticket #40. The Save button takes the in-memory Plan (after
drag-to-reorder and profile edits) and persists it via
planLoader.savePlan. Without Save, the operator's edits are lost on
reload.

## What Changes

- v2/src/routes/Editor.tsx gets a Save button in the toolbar.
- The button is enabled when the in-memory Plan differs from the
  loaded Plan (dirty state). Disabled when clean.
- Clicking Save calls planLoader.savePlan(name, plan). On success,
  the dirty flag clears and a brief "Saved" message appears.

## Capabilities

### New Capabilities
- `tauri-dag-save-button`: the Save button + dirty-state tracking in the editor.

## Impact

- v2/src/routes/Editor.tsx (add Save button + dirty tracking).
- v2/src/components/SaveButton.tsx (new; presentational).
