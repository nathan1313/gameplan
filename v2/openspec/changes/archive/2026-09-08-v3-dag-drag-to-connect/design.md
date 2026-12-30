# Design: v3-dag-drag-to-connect

## Context

PlanCanvas already imports React Flow and renders a graph from
`nodes` and `edges` arrays parsed out of a gameplan YAML. The
graph is read-only: the operator sees the structure but can't
modify it. The Save button is wired to nothing.

The change makes the canvas actually editable while keeping the
save format compatible with v1 (the YAML schema on disk is
unchanged; only the in-app editor surface changes).

## Decisions

### React Flow `onConnect`

React Flow's `onConnect` callback fires when the user releases
a drag from a node's source handle onto another node's target
handle. The callback receives a `Connection` with `source` and
`target` node ids. We append that to the `edges` state.

```
onConnect={(conn) => setEdges((eds) => addEdge({ ...conn, animated: false }, eds))}
```

`addEdge` from `@xyflow/react` handles the React-idiomatic
append and re-render.

### Cycle detection on save

gameplan's executor runs steps sequentially, so a cycle is a
logic error, not a hang. We detect it via Kahn's algorithm
(topological sort, see if any node is never visited). If a
cycle exists, the save still proceeds but a red toast warns
the operator which nodes form the cycle.

```
WARNING: cycle detected through steps: code, validate, code
The plan was saved; remove one of these edges to make it valid.
```

### Save format

The Rust `save_plan` command reads the existing file, mutates
the `steps:` list to match the new `nodes` array, and writes
back. It uses `serde_yaml` and re-serializes the whole plan.
We keep `parameters`, `budget_usd`, and any other top-level
key on each step.

### Right-click delete

React Flow supports `onNodesDelete` and `onEdgesDelete` when
the canvas is in "selectable" mode. We enable those, plus a
custom context menu item for clarity. The simplest UX: right-
click an edge → "Delete" item → edge disappears from state.

### Keyboard

- `Delete` or `Backspace` while a node/edge is selected: removes
  it (React Flow's default behavior; we just enable it).
- `Cmd+Z`: not implemented in v1. Documented in the proposal's
  out-of-scope list.

## ASCII sketch

```
                ┌──────────────┐
                │  fetch       │
                │  fetch_issue │
                │  (no profile)│
                └──────┬───────┘
                       │ drag from right handle
                       │ ─ ─ ─ ─ ─ ─ ─ ─ ┐
                       ▼                 │
                ┌──────────────┐         │
                │  code        │◀ ─ ─ ─ ┘
                │ do_attempt_fix│       (cursor drops here)
                │ example-coder │
                └──────┬───────┘
                       │
                       ▼
                ┌──────────────┐
                │  validate    │
                └──────────────┘
```

After release: new edge `fetch → code` is added to the edges
array. State update is synchronous. Save button is dirty
(visual indicator).

## Risks

- **Auto-save conflict**: if two Tauri windows edit the same
  plan, last-write-wins. v1 is single-operator, so we don't
  need a lockfile. Documented.
- **Plan YAML schema drift**: if the v1 CLI adds a new step
  field that the GUI doesn't know about, the GUI's
  re-serialization will drop it. Mitigated by using
  `serde_yaml::Value` for unknown fields, not a strict struct.
- **React Flow bundle size**: React Flow is already a dep.
  No new dependency.
