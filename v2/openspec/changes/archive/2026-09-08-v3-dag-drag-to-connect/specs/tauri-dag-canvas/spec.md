## MODIFIED Requirements

### Requirement: PlanCanvas renders one node per step

`PlanCanvas` MUST render one React Flow node per `Plan.steps[]`
entry, with edges derived from `Plan.edges[]` if present
(non-empty array); otherwise the linear fallback applies (i ->
i+1).

#### Scenario: empty plan renders no nodes
- **WHEN** the loaded plan has steps=[]
- **THEN** PlanCanvas renders no nodes and no edges.

#### Scenario: single-step plan renders one node
- **WHEN** the loaded plan has one step
- **THEN** PlanCanvas renders one node (and no edges, since there's no successor).

#### Scenario: multi-step plan renders nodes + edges
- **WHEN** the loaded plan has N>=2 steps
- **THEN** PlanCanvas renders N nodes and (N-1) edges connecting step i to step i+1.

#### Scenario: explicit edges override the linear default
- **WHEN** the loaded plan has `edges=[{source: "fetch", target: "validate"}]` and 3 steps
- **THEN** PlanCanvas renders 3 nodes and 1 edge: `fetch -> validate` (the explicit edge), and the implicit `fetch -> code` and `code -> validate` linear edges are NOT rendered.

## ADDED Requirements

### Requirement: Drag-to-connect creates new edges

The user MUST be able to create a new edge by dragging from a
node's source handle (right edge) to another node's target
handle (left edge). On drop, the new edge is added to the
in-memory edges state and `onEdgesChange` fires.

#### Scenario: drag from source to target creates an edge
- **WHEN** the user drags from the "code" node's source handle and drops on the "validate" node's target handle
- **THEN** an edge `code -> validate` is added to the in-memory edges array and onEdgesChange is called with the new array.

#### Scenario: self-loop is rejected
- **WHEN** the user drags from a node's source handle and drops on the same node's target handle
- **THEN** no edge is created and no callback fires.

#### Scenario: duplicate edge is rejected
- **WHEN** the user attempts to create an edge that already exists
- **THEN** no duplicate edge is created and the existing edge is unchanged.

### Requirement: Right-click context menu deletes nodes and edges

Right-clicking a node or edge MUST show a context menu with a
single "Delete" item. Selecting Delete MUST remove the node
(respectively edge) from the in-memory state.

#### Scenario: delete an edge
- **WHEN** the user right-clicks an edge and selects Delete
- **THEN** the edge is removed from the in-memory edges array and onEdgesChange fires.

#### Scenario: delete a node
- **WHEN** the user right-clicks a node and selects Delete
- **THEN** the node AND any edges that touch it (in or out) are removed from the in-memory state and onChange fires for both steps and edges.

### Requirement: Keyboard delete removes selected items

The user MUST be able to select a node or edge (via click) and
remove it with the Delete or Backspace key.

#### Scenario: Delete key removes the selected edge
- **WHEN** an edge is selected (single click) and the user presses Delete
- **THEN** the edge is removed from the in-memory state.

### Requirement: Cycle warning on save

When the user saves a plan with a cycle in its edge graph, the
GUI MUST show a warning naming the cycle's nodes but MUST still
persist the plan (gameplan's executor handles cycles by ignoring
the back-edges at runtime).

#### Scenario: cycle warning on save
- **WHEN** the user saves a plan with edges forming a cycle `code -> validate -> code`
- **THEN** a non-blocking warning toast appears naming `code` and `validate`, and the plan is written to disk.
