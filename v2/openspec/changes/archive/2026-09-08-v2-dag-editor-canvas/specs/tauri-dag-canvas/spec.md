## Purpose

The React Flow canvas component for the DAG editor. Renders a plan
as a vertical sequence of nodes; drag-to-reorder updates the
in-memory Plan state.

## ADDED Requirements

### Requirement: PlanCanvas renders one node per step

`PlanCanvas` MUST render one React Flow node per `Plan.steps[]`
entry, with edges connecting each to the next.

#### Scenario: empty plan renders no nodes
- **WHEN** the loaded plan has steps=[]
- **THEN** PlanCanvas renders no nodes and no edges.

#### Scenario: single-step plan renders one node
- **WHEN** the loaded plan has one step
- **THEN** PlanCanvas renders one node (and no edges, since there's no successor).

#### Scenario: multi-step plan renders nodes + edges
- **WHEN** the loaded plan has N>=2 steps
- **THEN** PlanCanvas renders N nodes and (N-1) edges connecting step i to step i+1.

### Requirement: Node content shows step id, class, and profile chips

Each node MUST display:
- step.id as the node header
- step.step (the class name) as the subheader
- step.profiles as a list of profile chips (empty list -> "(no profile)")

#### Scenario: node renders all step fields
- **WHEN** a step has id="code", step="do_attempt_fix", profiles=["example-coder", "example-coder-k25"]
- **THEN** the node shows "code" as the header, "do_attempt_fix" as the subheader, and the two profile chips.

### Requirement: Drag-to-reorder updates the in-memory Plan

When the user drags a node to a new position, PlanCanvas MUST call
an `onReorder` callback with the new steps[] array.

#### Scenario: drag updates the Plan
- **WHEN** the user drags the "code" node to between "fetch" and "validate"
- **THEN** the parent's onReorder callback fires with the steps array reordered such that "code" is in the new position.
