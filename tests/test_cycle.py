"""Tests for bounded DAG cycles.

When one or more edges in a plan declare `cycle: true`, the runner
visits each step in the cycle up to its `cycle_max_iterations`
cap. After the cap, the cycle step is treated as a no-op (the
edge is still traversed, but the step itself doesn't re-run).

This is the foundation for self-healing merge: the cycle is
  do_merge_pr -> (cycle) -> do_resolve_conflicts -> (cycle) -> do_merge_pr
and `do_resolve_conflicts.cycle_max_iterations` caps the loop.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from gameplan.plan import Edge, Gameplan, Step


# =============================================================================
# Edge.cycle and Step.cycle_max_iterations data shape
# =============================================================================


class TestCycleDataShape:
    def test_edge_cycle_defaults_to_false(self) -> None:
        edge = Edge(source="a", target="b")
        assert edge.cycle is False

    def test_edge_cycle_from_yaml(self) -> None:
        edge = Edge.from_yaml({"source": "a", "target": "b", "cycle": True})
        assert edge.cycle is True

    def test_edge_cycle_from_yaml_default(self) -> None:
        edge = Edge.from_yaml({"source": "a", "target": "b"})
        assert edge.cycle is False

    def test_step_cycle_max_iterations_default(self) -> None:
        step = Step(id="a", step="noop")
        assert step.cycle_max_iterations is None

    def test_step_cycle_max_iterations_from_yaml(self) -> None:
        step = Step.from_yaml(
            {"id": "a", "step": "noop", "cycle_max_iterations": 3}
        )
        assert step.cycle_max_iterations == 3


# =============================================================================
# Validation: cycles require cycle=True on all edges
# =============================================================================


class TestValidationPermitsOptInCycles:
    """An undeclared cycle is rejected. A declared cycle is permitted
    only when at least one step in the cycle has cycle_max_iterations.
    """

    def test_acyclic_plan_passes(self) -> None:
        plan = Gameplan(
            name="test",
            steps=[Step(id="a", step="noop"), Step(id="b", step="noop")],
            edges=[Edge(source="a", target="b")],
        )
        assert plan.validate(registered_steps={"noop"}, registered_profiles=set()) == []

    def test_undeclared_two_node_cycle_rejected(self) -> None:
        plan = Gameplan(
            name="test",
            steps=[Step(id="a", step="noop"), Step(id="b", step="noop")],
            edges=[
                Edge(source="a", target="b"),
                Edge(source="b", target="a"),  # undeclared cycle
            ],
        )
        errs = plan.validate(registered_steps={"noop"}, registered_profiles=set())
        assert any("undeclared cycle" in e for e in errs)

    def test_declared_cycle_without_cap_rejected(self) -> None:
        """A cycle edge with cycle=True but no max_iterations is
        rejected — otherwise the runner would loop forever."""
        plan = Gameplan(
            name="test",
            steps=[Step(id="a", step="noop"), Step(id="b", step="noop")],
            edges=[
                Edge(source="a", target="b", cycle=True),
                Edge(source="b", target="a", cycle=True),
            ],
        )
        errs = plan.validate(registered_steps={"noop"}, registered_profiles=set())
        assert any("cycle_max_iterations" in e for e in errs)

    def test_declared_cycle_with_cap_passes(self) -> None:
        plan = Gameplan(
            name="test",
            steps=[
                Step(id="a", step="noop", cycle_max_iterations=3),
                Step(id="b", step="noop", cycle_max_iterations=2),
            ],
            edges=[
                Edge(source="a", target="b", cycle=True),
                Edge(source="b", target="a", cycle=True),
            ],
        )
        errs = plan.validate(registered_steps={"noop"}, registered_profiles=set())
        assert errs == [], f"expected no errors, got {errs}"

    def test_declared_three_node_cycle_with_cap_passes(self) -> None:
        """a -> b -> c -> a. Every cycle step has the cap."""
        plan = Gameplan(
            name="test",
            steps=[
                Step(id="a", step="noop", cycle_max_iterations=3),
                Step(id="b", step="noop", cycle_max_iterations=3),
                Step(id="c", step="noop", cycle_max_iterations=3),
            ],
            edges=[
                Edge(source="a", target="b", cycle=True),
                Edge(source="b", target="c", cycle=True),
                Edge(source="c", target="a", cycle=True),
            ],
        )
        errs = plan.validate(registered_steps={"noop"}, registered_profiles=set())
        assert errs == [], f"expected no errors, got {errs}"

    def test_declared_cycle_with_undeclared_step_rejected(self) -> None:
        """One cycle step missing cycle_max_iterations → reject."""
        plan = Gameplan(
            name="test",
            steps=[
                Step(id="a", step="noop", cycle_max_iterations=3),
                Step(id="b", step="noop"),  # undeclared
            ],
            edges=[
                Edge(source="a", target="b", cycle=True),
                Edge(source="b", target="a", cycle=True),
            ],
        )
        errs = plan.validate(registered_steps={"noop"}, registered_profiles=set())
        assert any("cycle_max_iterations" in e for e in errs)


# =============================================================================
# Validation: cycle edge to non-cycle step is an error
# =============================================================================
# (Not currently checked: a cycle edge from a non-cycle step into a
# cycle step is just a normal forward edge from the runner's POV.
# The runner treats cycle_max_iterations on the target as the
# only requirement.)


# =============================================================================
# to_yaml round-trip
# =============================================================================


class TestYamlRoundTrip:
    def test_cycle_field_survives_round_trip(self) -> None:
        plan = Gameplan(
            name="test",
            steps=[Step(id="a", step="noop", cycle_max_iterations=2), Step(id="b", step="noop")],
            edges=[
                Edge(source="a", target="b", cycle=True),
                Edge(source="b", target="a", cycle=True),
            ],
        )
        s = plan.to_yaml()
        assert "cycle: true" in s
        assert "cycle_max_iterations: 2" in s

        # And re-load.
        import yaml as _yaml
        loaded = Gameplan(name="test")
        # Quick parse via the same shape as from_yaml but in-memory.
        data = _yaml.safe_load(s)
        loaded_steps = [Step.from_yaml(sd) for sd in data["steps"]]
        loaded_edges = [Edge.from_yaml(ed) for ed in data["edges"]]
        assert loaded_edges[0].cycle is True
        assert loaded_steps[0].cycle_max_iterations == 2

    def test_non_cycle_edge_omitted_from_yaml(self) -> None:
        plan = Gameplan(
            name="test",
            steps=[Step(id="a", step="noop"), Step(id="b", step="noop")],
            edges=[Edge(source="a", target="b", cycle=False)],
        )
        s = plan.to_yaml()
        assert "cycle: true" not in s


def _parse_yaml_for_test(s: str) -> dict[str, Any]:
    """Tiny shim so we don't import yaml at module level just for this."""
    import yaml
    return yaml.safe_load(s)
