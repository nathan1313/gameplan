# Design: v1-dag-execution

## Context

v1's `runner.py` does `for step_def in plan.steps:`, ignoring
any edge graph. v2's GUI now writes a real `edges[]` field
(v3-dag-drag-to-connect). The v1 runtime needs to honor it.

The change is contained to two files (`plan.py` and `runner.py`)
plus tests. No new CLI flags, no schema migration, no v1
backward-compatibility break (linear plans still work because
the v1 sequential iteration is the topological sort of an
empty edge graph).

## Decisions

### Topological sort algorithm

Kahn's algorithm. Linear in edges + nodes. Easy to implement
and easy to test.

- Build the in-degree map and adjacency list from
  `plan.edges`.
- Seed the queue with all nodes that have in-degree 0 (i.e.
  no incoming edge).
- Repeatedly dequeue, run the step, decrement the in-degree
  of its successors, enqueue any that reach 0.
- Steps not reachable from any edge source are STILL run
  (in declared list order, before the topological walk
  starts) to preserve the v1 linear behavior for partial DAGs.
- Cycles: at the end, if any node remains unvisited, the
  remaining nodes form a cycle. Detect this and either
  warn-and-skip (degraded) or refuse-to-run (strict).
  v1 should REFUSE — the GUI's v2 already warns on save,
  but v1 without v2 has no warning, and silently dropping
  steps is a footgun.

### `defer: true` handling

Deferred steps (the `pr` step in `example-default.yaml`) run
after all non-deferred steps. The runner splits the
topological order into a deferred-trail and inserts the
deferred steps at the end (preserving their relative order
from the topological walk).

Edge case: a deferred step has no incoming edges (i.e. it's
the only step). It runs last anyway, by the deferred-trail
rule. This matches v1's current behavior.

### Schema version

v1 plan YAMLs are version-less today. The new `edges` field
is purely additive; existing linear plans continue to work
without modification. v1's `Gameplan.from_yaml` treats
`edges` as optional. We do NOT introduce a `version: 2`
field on the plan schema; the v2 `save_plan` merge logic
already preserves unknown top-level keys, so a v2 GUI
author can add `version: 2` if they want to gate
forward-incompatible changes later.

### Cycle detection at validate() time

`validate()` runs Kahn's algorithm too. If any node has
non-zero in-degree after the walk, the graph has a cycle
and the plan is rejected. This is the same algorithm the v2
GUI uses, but on the v1 side. The error message names the
unvisited nodes (the cycle's members) and tells the operator
which edges to remove.

### Why not a generic DAG executor

v1 plans are small (4-8 steps typical). A full DAG executor
with parallel branches, conditional edges, and fan-out is
out of scope. The current change implements the bare
minimum: topological order + deferred-trail. If a future
v1 needs branches, that's a separate change.

## ASCII sketch

```
plan.yaml:
  name: example
  steps:
    - id: fetch
    - id: code
    - id: validate
    - id: pr        # defer: true
  edges:
    - {source: fetch, target: code}
    - {source: code, target: validate}
    - {source: validate, target: pr}

Topological walk: fetch → code → validate → pr (deferred last)

result:
  1. fetch runs
  2. code runs
  3. validate runs
  4. pr runs (deferred-trail)
```

## Risks

- **Plan files with edges but no `validate()` integration**:
  v1's `plan from_yaml` will parse the edges, but the runner
  would still iterate linearly. This change updates BOTH
  `from_yaml` and the runner; partial integration is not
  committed. The change is atomic.
- **Cycle in v1-only plans (no v2 GUI)**: a v1 user hand-
  editing edges could create a cycle. `validate()` catches
  this. The error message guides them to which edges to
  remove.
- **Tests need realistic fixtures**: a YAML with edges and
  a linear fallback fixture covers the schema; the runner
  test uses a real `example-default`-shaped plan with the
  existing edges to confirm the ordering matches.
