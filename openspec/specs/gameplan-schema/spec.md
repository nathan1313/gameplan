# gameplan-schema Specification

## Purpose
The YAML schema for a gameplan `Plan` file at
`~/.gameplan/plans/<name>.yaml`. Owned by the v1 runtime; the v2
GUI reads from and writes to this schema.

## Requirements

### Requirement: Plan YAML supports an optional edges field

The Plan YAML MUST support an optional `edges:` top-level
list. Each entry has `source: <step_id>` and `target: <step_id>`.
When present and non-empty, the runtime MUST execute steps in
the order defined by the edge graph (topological sort). When
absent or empty, the runtime MUST execute steps in declared
list order (the current linear behavior, preserved for
backward compatibility).

#### Scenario: linear plan (no edges) executes in declared order
- **WHEN** a plan has 4 steps and no `edges:` field
- **THEN** the runtime executes the steps in declared list order: step 0, step 1, step 2, step 3.

#### Scenario: explicit edges override the linear default
- **WHEN** a plan has 3 steps and `edges: [{source: "fetch", target: "validate"}]`
- **THEN** the runtime executes fetch, then validate, then code (the topological sort fills in the unconstrained node).

### Requirement: Gameplan.validate() rejects malformed edges

`Gameplan.validate()` MUST reject a plan that has:
- An edge whose `source` or `target` doesn't reference an
  existing step id.
- A self-loop (edge whose source == target).
- A duplicate edge (same source + same target appearing twice).

The error message MUST name the offending step id(s).

#### Scenario: edge references unknown step
- **WHEN** `edges: [{source: "fetch", target: "missing"}]` and no step has id "missing"
- **THEN** validate() returns an error naming "missing".

#### Scenario: self-loop
- **WHEN** `edges: [{source: "code", target: "code"}]`
- **THEN** validate() returns an error naming "code".

#### Scenario: duplicate edge
- **WHEN** `edges: [{source: "a", target: "b"}, {source: "a", target: "b"}]`
- **THEN** validate() returns an error naming the duplicate.

### Requirement: Gameplan.validate() rejects cycles

`Gameplan.validate()` MUST reject a plan whose edge graph
contains a cycle. The error message MUST name the cycle's
nodes (in traversal order).

#### Scenario: simple 2-node cycle
- **WHEN** `edges: [{source: "a", target: "b"}, {source: "b", target: "a"}]`
- **THEN** validate() returns an error naming both "a" and "b".

### Requirement: Runner honors topological order

The runner MUST execute steps in topological order over the
edge graph. Steps with `defer: true` MUST run after all
non-deferred steps regardless of where they sit in the graph.

#### Scenario: deferred step runs last
- **WHEN** a plan has a deferred step "pr" with `defer: true` and a non-deferred step "validate" that the pr step depends on
- **THEN** the runner executes validate first, then pr.

#### Scenario: unreachable step is still run
- **WHEN** a plan has step "dead-end" with no incoming edges and step "main" which is the graph's actual entry point
- **THEN** the runner executes both steps; "dead-end" runs in declared list order (or first if no predecessors).

### Requirement: from_yaml and to_yaml round-trip the edges field

`Gameplan.from_yaml` MUST parse the `edges` field if present.
`Gameplan.to_yaml` MUST include the `edges` field in the
serialized output if the in-memory list is non-empty. A plan
without edges MUST round-trip without an `edges:` key in the
output (preserve v1 file format on round-trip).

#### Scenario: round-trip with edges
- **WHEN** a plan has `edges: [{source: "a", target: "b"}]`
- **THEN** after `from_yaml(...)` → `to_yaml()`, the serialized YAML still contains the same edge.

#### Scenario: round-trip without edges
- **WHEN** a plan has no `edges` field
- **THEN** after `from_yaml(...)` → `to_yaml()`, the serialized YAML has no `edges:` key (matches v1 format).
