"""Gameplan + Step dataclasses.

A Gameplan is a DAG composition of Steps + Profiles. v1 supports
both linear execution (steps in declaration order, the v1 default)
and explicit DAG execution (the `edges` field). v2's GUI writes
edges; v1 honors them. Backward-compatible: plans without an
`edges` field run linearly as before.

File format (YAML):
  name: <string>
  description: |
    <multiline string>
  steps:
    - id: <string>
      step: <string>            # registered step name
      profiles:                 # profile names (optional)
        - <name>
        - <name>
      retry_on:                 # optional, e.g. ["parse_miss", "infra_failure"]
        - <string>
      max_attempts: 3           # default 1
      timeout: 900               # default 900 (15 min)
      defer: false               # default false
  edges:                        # optional, default = linear (i -> i+1)
    - source: <step_id>
      target: <step_id>
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml


@dataclass
class Step:
    """One step in a gameplan. References a registered Step class
    (by name) plus optional profiles for Mixture-of-Agents within
    the step.
    """

    id: str
    step: str
    profiles: list[str] = field(default_factory=list)
    retry_on: list[str] = field(default_factory=list)
    max_attempts: int = 1
    timeout: int = 900
    defer: bool = False
    # If this step is part of a declared cycle (one or more
    # edges pointing back into it via Edge.cycle=True), cap the
    # total visits at this number. Used by the runner to halt a
    # self-healing-merge loop after N conflict-resolution rounds.
    # None = not a cycle step (default; the runner treats it as
    # non-cyclic and visits at most once).
    cycle_max_iterations: Optional[int] = None
    # Fast Classifier gate (ported from crewai-pipeline): when true,
    # do_validate_fix skips the cross-vendor review for trivial diffs
    # (<=10 +/- lines, 1 file, no structural tokens). Plan-level
    # opt-in — the per-project fast_path_enabled flag, reborn.
    skip_trivial: bool = False
    # do_create_pr only: open the PR as a draft. Whether a PR is a
    # draft is pipeline policy — it belongs to the plan, not the
    # step. Default True preserves the pre-field behavior.
    draft_pr: bool = True
    # do_run_tests only: shell command to run in the worktree
    # (exit 0 = passed). None = the xcodebuild path, which needs
    # test_scheme (and optionally test_destination). The step is
    # project-agnostic only through these fields — the pre-field
    # version hardcoded one app's scheme and simulator.
    test_command: Optional[str] = None
    test_scheme: Optional[str] = None
    test_destination: Optional[str] = None

    @classmethod
    def from_yaml(cls, data: dict[str, Any]) -> "Step":
        if not isinstance(data, dict):
            raise ValueError(f"step entry must be a dict, got {type(data).__name__}")
        return cls(
            id=data.get("id", ""),
            step=data.get("step", ""),
            profiles=data.get("profiles", []),
            retry_on=data.get("retry_on", []),
            max_attempts=data.get("max_attempts", 1),
            timeout=data.get("timeout", 900),
            defer=data.get("defer", False),
            cycle_max_iterations=data.get("cycle_max_iterations"),
            skip_trivial=data.get("skip_trivial", False),
            draft_pr=data.get("draft_pr", True),
            test_command=data.get("test_command"),
            test_scheme=data.get("test_scheme"),
            test_destination=data.get("test_destination"),
        )


@dataclass(frozen=True)
class Edge:
    """A directed edge in the plan's DAG. source -> target.

    v1 plans are forward-only: the runner walks `source` then
    `target`. Self-loops and duplicate edges are rejected by
    Gameplan.validate() before execution starts.

    `condition` (optional): the edge only activates when the source
    step's outcome matches it (case-insensitive) — e.g. a
    do_jev_classify step with `jev_question_type: choice` and
    edges conditioned on each option id (e.g. "billing",
    "technical") routes the run. For `noul` questions the outcomes
    are "pass"/"fail"; for `score` they are "high"/"medium"/"low".
    None = unconditional.
    """

    source: str
    target: str
    condition: Optional[str] = None
    # When True, this edge may participate in a DAG cycle (e.g.
    # merge → resolve_conflicts → merge for self-healing merge).
    # ALL edges in a cycle must have cycle=True, AND at least one
    # step in the cycle must set cycle_max_iterations.
    cycle: bool = False

    @classmethod
    def from_yaml(cls, data: dict[str, Any]) -> "Edge":
        if not isinstance(data, dict):
            raise ValueError(f"edge entry must be a dict, got {type(data).__name__}")
        return cls(
            source=data.get("source", ""),
            target=data.get("target", ""),
            condition=data.get("condition"),
            cycle=bool(data.get("cycle", False)),
        )


@dataclass
class Gameplan:
    """A DAG composition of Steps + Profiles.

    When `edges` is empty (or absent in YAML), the runtime walks
    `steps` in declared order (the original v1 behavior). When
    `edges` is non-empty, the runtime walks them in topological
    order, with deferred steps (`Step.defer == True`) run after
    all non-deferred steps regardless of where they sit in the
    graph.
    """

    name: str
    description: str = ""
    steps: list[Step] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    source_path: Optional[Path] = None

    @classmethod
    def from_yaml(cls, path: Path) -> "Gameplan":
        """Load a gameplan from YAML. Validates structure but NOT
        against registered step names or profile names — that's the
        runner's job at execution time. We validate here only that
        step IDs are unique and structurally well-formed.
        """
        data = yaml.safe_load(path.read_text())
        if not isinstance(data, dict):
            raise ValueError(f"gameplan YAML must be a dict, got {type(data).__name__}")
        steps_data = data.get("steps", [])
        if not isinstance(steps_data, list):
            raise ValueError(f"steps must be a list, got {type(steps_data).__name__}")
        edges_data = data.get("edges", [])
        if not isinstance(edges_data, list):
            raise ValueError(f"edges must be a list, got {type(edges_data).__name__}")
        return cls(
            name=data.get("name", ""),
            description=data.get("description", ""),
            steps=[Step.from_yaml(s) for s in steps_data],
            edges=[Edge.from_yaml(e) for e in edges_data],
            source_path=path,
        )

    def to_yaml(self) -> str:
        """Serialize back to YAML.

        The `edges` field is omitted from the output when empty,
        matching the v1 plan format on round-trip for plans
        without an explicit edge graph.
        """
        data: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "steps": [],
        }
        for s in self.steps:
            step_data: dict[str, Any] = {"id": s.id, "step": s.step}
            if s.profiles:
                step_data["profiles"] = s.profiles
            if s.retry_on:
                step_data["retry_on"] = s.retry_on
            if s.max_attempts != 1:
                step_data["max_attempts"] = s.max_attempts
            if s.timeout != 900:
                step_data["timeout"] = s.timeout
            if s.defer:
                step_data["defer"] = True
            if s.cycle_max_iterations is not None:
                step_data["cycle_max_iterations"] = s.cycle_max_iterations
            data["steps"].append(step_data)
        if self.edges:
            data["edges"] = [
                {
                    "source": e.source,
                    "target": e.target,
                    **({"cycle": True} if e.cycle else {}),
                }
                for e in self.edges
            ]
        return yaml.safe_dump(data, sort_keys=False)

    def validate(
        self,
        registered_steps: set[str],
        registered_profiles: set[str],
    ) -> list[str]:
        """Returns list of error messages; empty if valid.

        Checks:
        - name is non-empty
        - steps is non-empty
        - step IDs are unique
        - each step's `step` field references a registered step name
        - each profile referenced by a step is registered
        - numeric constraints (max_attempts >= 1, timeout >= 1)
        - each edge's source and target reference real step IDs
        - no self-loops (source == target)
        - no duplicate edges (same source + same target twice)
        - the edge graph has no cycles
        """
        errors: list[str] = []
        if not self.name:
            errors.append("name is required")
        if not self.steps:
            errors.append("steps is empty")
        seen_ids: set[str] = set()
        for s in self.steps:
            if not s.id:
                errors.append("step missing id")
            elif s.id in seen_ids:
                errors.append(f"duplicate step id: {s.id!r}")
            else:
                seen_ids.add(s.id)
            if not s.step:
                errors.append(f"step {s.id!r} missing 'step' field")
            elif s.step not in registered_steps:
                errors.append(
                    f"step {s.id!r} references unregistered step {s.step!r}"
                )
            for p in s.profiles:
                if p not in registered_profiles:
                    errors.append(
                        f"step {s.id!r} references unregistered profile {p!r}"
                    )
            if s.max_attempts < 1:
                errors.append(
                    f"step {s.id!r} max_attempts must be >= 1 (got {s.max_attempts})"
                )
            if s.timeout < 1:
                errors.append(
                    f"step {s.id!r} timeout must be >= 1 (got {s.timeout})"
                )
        # Edge validation only when steps are otherwise sound.
        # Skipping edge checks if step IDs aren't unique is mostly
        # a courtesy — a missing id makes most edge errors
        # confusing.
        if seen_ids and not any("missing id" in e for e in errors):
            valid_ids = seen_ids
            # Same source+target is legal with DIFFERENT conditions
            # (validate --success--> tests AND --trivial-skip-->
            # tests); only an exact source+target+condition repeat
            # is a duplicate.
            seen_edges: set[tuple[str, str, Optional[str]]] = set()
            for e in self.edges:
                if e.source not in valid_ids:
                    errors.append(
                        f"edge {e.source!r} -> {e.target!r}: source {e.source!r} "
                        f"is not a known step id"
                    )
                    continue
                if e.target not in valid_ids:
                    errors.append(
                        f"edge {e.source!r} -> {e.target!r}: target {e.target!r} "
                        f"is not a known step id"
                    )
                    continue
                if e.source == e.target:
                    errors.append(
                        f"edge {e.source!r} -> {e.target!r}: self-loop"
                    )
                    continue
                key = (e.source, e.target, e.condition)
                if key in seen_edges:
                    errors.append(
                        f"edge {e.source!r} -> {e.target!r}: duplicate edge"
                    )
                    continue
                seen_edges.add(key)
            # Cycle detection (Kahn's algorithm) — only meaningful
            # when no individual edge is malformed.
            if not any("edge " in e for e in errors):
                cycle_err = self._validate_no_cycle()
                if cycle_err:
                    errors.append(cycle_err)
        return errors

    def _validate_no_cycle(self) -> Optional[str]:
        """Cycle detection. Returns an error string naming the
        cycle's node ids, or None if the graph is acyclic OR
        all cycles are opt-in (Edge.cycle == True) and bounded
        (at least one step in the cycle declares
        cycle_max_iterations).

        An empty edge list trivially passes (the runner falls
        back to linear order).

        Strategy:
        1. Build the acyclic subgraph by dropping edges with
           cycle=True.
        2. Run Kahn's algorithm on the acyclic subgraph.
        3. If a cycle remains, it's undeclared → error.
        4. Find SCCs over the cycle-only edges. Each SCC must
           contain at least one step with cycle_max_iterations.
        """
        if not self.edges:
            return None

        from collections import deque

        in_degree: dict[str, int] = {s.id: 0 for s in self.steps}
        adj: dict[str, list[str]] = {s.id: [] for s in self.steps}
        for e in self.edges:
            if e.cycle:
                continue
            if e.source in in_degree and e.target in in_degree:
                in_degree[e.target] = in_degree.get(e.target, 0) + 1
                adj[e.source].append(e.target)
        # Seed the queue with zero-in-degree nodes (declared order
        # tie-breaks determinism).
        queue: deque[str] = deque(
            sid for sid in self.step_ids() if in_degree.get(sid, 0) == 0
        )
        visited = 0
        while queue:
            sid = queue.popleft()
            visited += 1
            for nxt in adj[sid]:
                in_degree[nxt] -= 1
                if in_degree[nxt] == 0:
                    queue.append(nxt)
        if visited < len(self.steps):
            unvisited = [sid for sid in self.step_ids() if in_degree.get(sid, 0) > 0]
            return (
                f"edge graph has an undeclared cycle through steps: "
                f"{', '.join(repr(s) for s in unvisited)}. "
                f"Add `cycle: true` to the edges in the cycle, or break the cycle."
            )

        # Find cycle-only SCCs and check max-iter invariant.
        missing_max_iter = self._find_cycle_groups()
        if missing_max_iter:
            return (
                f"declares a cycle but no step in the cycle sets "
                f"cycle_max_iterations: "
                f"{', '.join(repr(s) for s in missing_max_iter)}. "
                f"Each cycle must have at least one step with cycle_max_iterations."
            )
        return None

    def _find_cycle_groups(self) -> list[str]:
        """Walk cycle-only edges to find SCCs.

        Returns missing_max_iter_nodes: cycle nodes that don't
        declare cycle_max_iterations on any step in their SCC.

        Issue #254: previously returned a 2-tuple with the
        first element always empty (kept "for future use" but
        never used). Deleted the dead return.
        """
        cyc_adj: dict[str, list[str]] = {s.id: [] for s in self.steps}
        for e in self.edges:
            if not e.cycle:
                continue
            if e.source in cyc_adj and e.target in cyc_adj:
                cyc_adj[e.source].append(e.target)

        # Tarjan's SCC to find strongly-connected components.
        index_counter = [0]
        stack: list[str] = []
        on_stack: set[str] = set()
        indices: dict[str, int] = {}
        lowlinks: dict[str, int] = {}
        sccs: list[list[str]] = []

        def strongconnect(v: str) -> None:
            indices[v] = index_counter[0]
            lowlinks[v] = index_counter[0]
            index_counter[0] += 1
            stack.append(v)
            on_stack.add(v)
            for w in cyc_adj.get(v, []):
                if w not in indices:
                    strongconnect(w)
                    lowlinks[v] = min(lowlinks[v], lowlinks[w])
                elif w in on_stack:
                    lowlinks[v] = min(lowlinks[v], indices[w])
            if lowlinks[v] == indices[v]:
                comp: list[str] = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) > 1:
                    sccs.append(comp)

        for s_id in self.step_ids():
            if s_id not in indices:
                strongconnect(s_id)

        # Self-loops count as cycles for max-iter purposes.
        for e in self.edges:
            if e.cycle and e.source == e.target and [e.source] not in sccs:
                sccs.append([e.source])

        missing_max_iter: list[str] = []
        for comp in sccs:
            # Every step in the cycle must declare
            # cycle_max_iterations. Defaulting to 1 would mean
            # "cycle, but only run each step once" — which is
            # equivalent to no cycle at all. We require explicit
            # caps so the operator owns the loop budget.
            steps_in_comp = [s for s in self.steps if s.id in comp]
            undeclared = [s for s in steps_in_comp if s.cycle_max_iterations is None]
            missing_max_iter.extend(s.id for s in undeclared)

        return missing_max_iter

    def topological_order(self) -> list[Step]:
        """Return the steps in topological order over the edge graph.

        - Steps with no incoming edges (or in a disconnected
          component) are visited in declared list order.
        - Deferred steps (Step.defer == True) are placed at the
          end of the returned list, in their topological order
          relative to each other. This matches v1's prior behavior
          where the pr step (defer: true) runs last.
        - An empty edge list falls back to declared list order.
        - Raises ValueError if the graph has a cycle (caller
          should have called validate() first; this is a safety
          net).

        Complexity: O(V log V + E) using Kahn's algorithm with a
        binary heap for the ready queue and pre-computed declared-
        order mapping for deterministic tie-breaking.
        """
        if not self.steps:
            return []
        if not self.edges:
            return list(self.steps)

        import heapq

        # Pre-compute declared-order index for O(1) order comparisons.
        declared_order: dict[str, int] = {
            sid: idx for idx, sid in enumerate(self.step_ids())
        }

        # Build adjacency and in-degree from edges.
        in_degree: dict[str, int] = {s.id: 0 for s in self.steps}
        adj: dict[str, list[str]] = {s.id: [] for s in self.steps}
        for e in self.edges:
            if e.source in in_degree and e.target in in_degree:
                in_degree[e.target] = in_degree.get(e.target, 0) + 1
                adj[e.source].append(e.target)

        # Min-heap of ready nodes: (declared_order, step_id) so heapq
        # gives us the earliest-declared node in O(log V) per pop and
        # O(log V) per push. Using step_id as a tie-break ensures
        # deterministic output even when two nodes share the same
        # declared_order (shouldn't happen with unique ids, but the
        # secondary key is free insurance).
        heap: list[tuple[int, str]] = [
            (declared_order[sid], sid)
            for sid in self.step_ids()
            if in_degree.get(sid, 0) == 0
        ]
        heapq.heapify(heap)

        ordered_ids: list[str] = []

        while heap:
            _order, sid = heapq.heappop(heap)  # O(log V)
            ordered_ids.append(sid)
            for nxt in adj[sid]:
                in_degree[nxt] -= 1
                if in_degree[nxt] == 0:
                    heapq.heappush(heap, (declared_order[nxt], nxt))  # O(log V)

        if len(ordered_ids) < len(self.steps):
            unvisited = [sid for sid in self.step_ids() if sid not in ordered_ids]
            raise ValueError(
                f"cannot topologically order plan with cycle through "
                f"{', '.join(repr(s) for s in unvisited)}"
            )
        by_id = {s.id: s for s in self.steps}
        # Split into non-deferred and deferred; deferred go at the
        # end in their relative topological order.
        non_deferred = [sid for sid in ordered_ids if not by_id[sid].defer]
        deferred = [sid for sid in ordered_ids if by_id[sid].defer]
        return [by_id[sid] for sid in non_deferred] + [by_id[sid] for sid in deferred]

    def step_by_id(self, step_id: str) -> Optional[Step]:
        """Return the step with the given id, or None."""
        for s in self.steps:
            if s.id == step_id:
                return s
        return None

    def step_ids(self) -> list[str]:
        """Ordered list of step IDs."""
        return [s.id for s in self.steps]
