## 1. PlanCanvas

- [x] 1.1 v2/src/components/PlanCanvas.tsx with ReactFlow canvas.
- [x] 1.2 Node component shows id / class / profile chips.
- [x] 1.3 Edges by index.
- [x] 1.4 Drag-to-reorder emits onReorder(newSteps).

## 2. Editor route

- [x] 2.1 v2/src/routes/Editor.tsx uses PlanCanvas; replaces placeholder.
- [x] 2.2 Calls planLoader.loadPlan on mount.

## 3. Tests

- [x] 3.1 Empty plan: 0 nodes.
- [x] 3.2 Single-step plan: 1 node, 0 edges.
- [x] 3.3 Multi-step plan: N nodes, N-1 edges.
- [x] 3.4 Drag reorder: onReorder fires with new array.

## 4. Validation

- [x] 4.1 pnpm test passes.
- [x] 4.2 tsc --noEmit passes.
- [x] 4.3 openspec validate.
