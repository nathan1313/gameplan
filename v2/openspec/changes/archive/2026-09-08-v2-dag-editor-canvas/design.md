## Context

React Flow is the standard library for node-based UIs in React.
v1 gameplan steps are sequential (linear DAG with one edge per
pair), so the canvas layout is a vertical sequence.

## Goals / Non-Goals

**Goals:**
- React Flow canvas with one node per step.
- Drag-to-reorder updates Plan state via callback.
- Node content shows id, class, and profile chips.

**Non-Goals:**
- Conditional edges (separate ticket; v2 deferred per epic #12).
- Profile picker editing (separate ticket #39).
- Save button (separate ticket #40).
- Branching DAGs (separate ticket; v2 deferred).

## Decisions

### Decision: vertical sequence as default

Linear DAG = vertical sequence with edges top-to-bottom. The
epic #12 body says "default layout is a vertical sequence."

### Decision: edges by array index

The i-th node has an edge to the (i+1)-th node. No conditional
edges, no loops. Simple and matches v1's sequential model.

### Decision: callback-driven, not local state

PlanCanvas is a controlled component — the parent owns the Plan
state. The canvas emits onReorder(newSteps) and the parent
decides what to do (validate, save, etc.).
