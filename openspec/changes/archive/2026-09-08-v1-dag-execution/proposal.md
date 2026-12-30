# Proposal: v1-dag-execution

## Why

The v2 GUI (v3-dag-drag-to-connect) now writes a `plan.edges[]`
field to the YAML. The v1 runtime (`src/gameplan/runner.py`)
ignores it — the runner does `for step_def in plan.steps:`, which
treats every plan as a linear DAG. The GUI's drag-to-connect
saves an edge graph to disk; the CLI loads it but executes
step-by-step as if `edges` weren't there. Result: the operator's
edits to the graph are silently ignored at runtime.

This change makes v1 honor the edges field, with backward
compatibility for the existing linear plans (when `edges` is
absent or empty, the runtime walks steps in order — the current
behavior).

## What Changes

- `Gameplan` gains an `edges: list[Edge]` field. `from_yaml`
  parses it; `to_yaml` serializes it (omitted when empty, to
  keep v1 plan files unchanged on round-trip).
- `Gameplan.validate()` extends to check each edge's source
  and target reference real step IDs, no self-loops, and no
  duplicate edges.
- The runner does topological sort over the edge graph and
  walks in dependency order. Steps not reachable from any
  start (steps with no incoming edge that isn't a "next"
  step) are still visited in declared order to preserve
  existing behavior for partial DAGs.
- The `defer: true` semantic is preserved: deferred steps
  (the pr step) run last regardless of where they sit in the
  topological order, mirroring the current behavior.
- Cycles are rejected at `validate()` time with a clear error
  naming the cycle's nodes — match the v2 GUI's cycle warning.

## Capabilities

- (new) `gameplan-schema`: the YAML schema for plans, including
  the new edges field. Currently un-speced.

## Impact

- `src/gameplan/plan.py`: add `Edge` dataclass, `edges` field on
  `Gameplan`, from_yaml/to_yaml, validate() extension.
- `src/gameplan/runner.py`: replace `for step_def in plan.steps:`
  with a topological walk.
- `tests/`: new tests for the edge parser, validator, runner
  ordering, and cycle detection.
- Approximately 200-300 lines including tests.

## Out of scope

- Parallel execution of independent steps (the v1 runner is
  sequential by design; parallelism is a v2+ concern).
- Conditional edges (when X then run Y else run Z) — not
  in the v1 schema; the GUI's edges are unconditional.
- The v1 gameplan CLI's flag surface — no new flags. The
  behavior change is automatic when the YAML has edges.
