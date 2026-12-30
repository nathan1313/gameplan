# Tasks: v1-dag-execution

- [x] 1.1 Add `Edge` dataclass to `src/gameplan/plan.py`
- [x] 1.2 Add `edges: list[Edge]` field to `Gameplan`
- [x] 1.3 Update `from_yaml` to parse the optional `edges` field
- [x] 1.4 Update `to_yaml` to serialize `edges` (omitted if empty)
- [x] 1.5 Extend `validate()` to check edge source/target IDs, no self-loops, no duplicate edges, no cycles
- [x] 1.6 Add `topological_order()` helper to `Gameplan` (Kahn's algorithm, including deferred-trail)
- [x] 1.7 Update `runner.py` to walk via `topological_order()` instead of `for step_def in plan.steps:`
- [x] 1.8 Tests: from_yaml parses edges; to_yaml round-trips; validate rejects unknown target; validate rejects self-loop; validate rejects duplicate; validate rejects cycle
- [x] 1.9 Tests: runner runs in topological order; deferred step runs last; linear plan still works (no `edges` field)
- [x] 1.10 Full pytest green; OpenSpec change validated + archived
