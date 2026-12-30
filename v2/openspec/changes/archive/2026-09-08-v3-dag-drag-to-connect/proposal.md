# Proposal: v3-dag-drag-to-connect

## Why

PlanCanvas.tsx renders the gameplan DAG with nodes and edges
from the loaded YAML, but it's a viewer, not an editor. Operators
can read a gameplan but can't reshape it without hand-editing
the YAML. The most common reshape — "add an edge between two
steps" — should be a 2-second click-and-drag, not a text edit.

The current Editor route shows the DAG with a "Save" button
that's effectively a no-op (it does nothing useful). The save
path needs to round-trip the new edges back to disk.

## What Changes

- **React Flow `onConnect` callback** wired up so dragging from
  one node's right handle to another node's left handle creates
  an edge.
- **Right-click context menu** on nodes and edges with a single
  "Delete" action (matches the existing React Flow patterns).
- **Save** button now writes the new graph back to disk via a
  new `save_plan` Tauri command, which preserves comments and
  unknown keys in the YAML.
- **Persistence** lives in `~/.gameplan/plans/<name>.yaml`,
  which is the same location the v1 CLI writes to.
- **Validation** on save: warn (don't block) on cycles, since
  gameplan's executor doesn't handle them. The warning shows
  the operator which nodes form the cycle.

## Capabilities

- (existing) `tauri-plan-editor` — extended. Was a viewer; now
  is an editor with persist. New requirements cover connect,
  delete, save, and cycle detection.

## Impact

- Frontend: `PlanCanvas.tsx` (~50 lines added), new
  `NodeContextMenu.tsx` + `EdgeContextMenu.tsx` (~30 lines each).
- Backend: `commands.rs` gains `save_plan(name, plan)` (~40 lines),
  plus its own `tauri-plan-persistence` test module.
- Test: 8-10 new vitest cases for the new callbacks; 3-4 cargo
  tests for save_plan.

## Out of scope

- Multi-select / box-select drag (react-flow supports it; we
  don't expose it for v1)
- Undo/redo (gameplan editor v1 is forward-only)
- Inline node config (separate change: v3-dag-inline-node-config)
- Visual themes / dark/light mode toggle (existing styling)
