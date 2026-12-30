## Why

The DAG editor (v2.5 series, sub-ticket of #25) renders a plan as a
React Flow canvas with one node per step. Drag-to-reorder updates
the in-memory Plan. This change is the canvas + drag handling; the
profile picker (#39) and save button (#40) build on it.

## What Changes

- New v2/src/components/PlanCanvas.tsx: React Flow canvas rendering one node per step.
- Each node shows: step id (header), step class name (subheader), profile chips.
- Edges connect each step to the next in a vertical sequence (default layout).
- Drag-to-reorder updates the in-memory Plan's steps[].
- v2/src/routes/Editor.tsx is rewritten to use PlanCanvas; the existing placeholder content is replaced.
- planLoader.loadPlan(name) is called on mount.
- Vitest + @testing-library/react tests cover: empty plan, single-step plan, multi-step plan, drag-to-reorder.

## Capabilities

### New Capabilities
- `tauri-dag-canvas`: the React Flow canvas component for the DAG editor. Drag-to-reorder updates Plan state.

## Impact

- v2/src/components/PlanCanvas.tsx (new)
- v2/src/routes/Editor.tsx (rewrite)
- v2/src/lib/dnd.ts (small helper: rotate an array, used by the drop handler)
- Tests: v2/src/components/PlanCanvas.test.tsx

## Blocked by

- #37 (TypeScript planLoader; on main already)
