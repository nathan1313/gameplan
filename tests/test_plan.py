"""Tests for Gameplan.topological_order() correctness and performance.

Acceptance criteria (issue #252):
- O(V + E) complexity (was O(N²))
- 1000-step DAG runs in < 100ms
- Output order matches existing behavior (regression)
- Tests: linear_chain, diamond_dag, 1000_steps, raises_on_cycle
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from gameplan.plan import Edge, Gameplan, Step


def _make_step(step_id: str, defer: bool = False) -> Step:
    """Helper to create a step with a given id."""
    return Step(id=step_id, step="noop", defer=defer)


# =============================================================================
# Basic correctness tests
# =============================================================================


class TestTopologicalOrderLinearChain:
    """Linear chain: a -> b -> c -> ... -> z.

    All nodes have exactly one incoming edge (except the first)
    and one outgoing edge (except the last). Topological order
    must be the declared order.
    """

    def test_three_step_chain(self) -> None:
        plan = Gameplan(
            name="linear-chain",
            steps=[_make_step("a"), _make_step("b"), _make_step("c")],
            edges=[
                Edge(source="a", target="b"),
                Edge(source="b", target="c"),
            ],
        )
        ordered = [s.id for s in plan.topological_order()]
        assert ordered == ["a", "b", "c"]

    def test_ten_step_chain(self) -> None:
        step_ids = [f"s{i}" for i in range(10)]
        steps = [_make_step(sid) for sid in step_ids]
        edges = [
            Edge(source=step_ids[i], target=step_ids[i + 1])
            for i in range(len(step_ids) - 1)
        ]
        plan = Gameplan(name="chain-10", steps=steps, edges=edges)
        ordered = [s.id for s in plan.topological_order()]
        assert ordered == step_ids

    def test_chain_with_deferred_at_end(self) -> None:
        """Deferred step runs last even in a chain."""
        plan = Gameplan(
            name="chain-defer",
            steps=[
                _make_step("a"),
                _make_step("b"),
                _make_step("c", defer=True),
            ],
            edges=[
                Edge(source="a", target="b"),
                Edge(source="b", target="c"),
            ],
        )
        ordered = [s.id for s in plan.topological_order()]
        assert ordered == ["a", "b", "c"]
        assert plan.topological_order()[-1].defer is True


class TestTopologicalOrderDiamondDAG:
    r"""Diamond DAG: multiple paths from source to sink.

       a
      / \
     b   c
      \ /
       d

    Topological order must have a first, d last, and b/c in between
    (in declared order since they're concurrent).
    """

    def test_diamond_order(self) -> None:
        plan = Gameplan(
            name="diamond",
            steps=[
                _make_step("a"),
                _make_step("b"),
                _make_step("c"),
                _make_step("d"),
            ],
            edges=[
                Edge(source="a", target="b"),
                Edge(source="a", target="c"),
                Edge(source="b", target="d"),
                Edge(source="c", target="d"),
            ],
        )
        ordered = [s.id for s in plan.topological_order()]
        assert ordered[0] == "a"
        assert ordered[-1] == "d"
        # b and c are concurrent siblings; they appear after a, before d
        assert set(ordered[1:3]) == {"b", "c"}

    def test_diamond_declared_order_tiebreak(self) -> None:
        """When two nodes are concurrent, declared order breaks ties."""
        plan = Gameplan(
            name="diamond",
            steps=[
                _make_step("a"),
                _make_step("b"),
                _make_step("c"),
                _make_step("d"),
            ],
            edges=[
                Edge(source="a", target="b"),
                Edge(source="a", target="c"),
                Edge(source="b", target="d"),
                Edge(source="c", target="d"),
            ],
        )
        ordered = [s.id for s in plan.topological_order()]
        # b comes before c in declared order
        assert ordered.index("b") < ordered.index("c")

    def test_three_level_dag(self) -> None:
        """Wider DAG with multiple sources and multiple sinks."""
        plan = Gameplan(
            name="three-level",
            steps=[
                _make_step("a1"),
                _make_step("a2"),
                _make_step("b1"),
                _make_step("b2"),
                _make_step("c1"),
            ],
            edges=[
                # Level 0 -> 1
                Edge(source="a1", target="b1"),
                Edge(source="a1", target="b2"),
                Edge(source="a2", target="b1"),
                Edge(source="a2", target="b2"),
                # Level 1 -> 2
                Edge(source="b1", target="c1"),
                Edge(source="b2", target="c1"),
            ],
        )
        ordered = [s.id for s in plan.topological_order()]
        # a1 and a2 are concurrent sources
        assert set(ordered[:2]) == {"a1", "a2"}
        # c1 is the sink
        assert ordered[-1] == "c1"
        # b1 and b2 come after their sources
        for b_id in ["b1", "b2"]:
            b_pos = ordered.index(b_id)
            assert ordered.index("a1") < b_pos
            assert ordered.index("a2") < b_pos
        # c1 comes after all b's
        assert ordered.index("c1") > ordered.index("b1")
        assert ordered.index("c1") > ordered.index("b2")


class TestTopologicalOrderCycle:
    """Cycle detection: topological_order must raise on cyclic graphs."""

    def test_two_node_cycle_raises(self) -> None:
        plan = Gameplan(
            name="cycle-2",
            steps=[_make_step("a"), _make_step("b")],
            edges=[
                Edge(source="a", target="b"),
                Edge(source="b", target="a"),
            ],
        )
        with pytest.raises(ValueError, match="cycle"):
            plan.topological_order()

    def test_three_node_cycle_raises(self) -> None:
        plan = Gameplan(
            name="cycle-3",
            steps=[_make_step("a"), _make_step("b"), _make_step("c")],
            edges=[
                Edge(source="a", target="b"),
                Edge(source="b", target="c"),
                Edge(source="c", target="a"),
            ],
        )
        with pytest.raises(ValueError, match="cycle"):
            plan.topological_order()

    def test_self_loop_raises(self) -> None:
        plan = Gameplan(
            name="self-loop",
            steps=[_make_step("a")],
            edges=[Edge(source="a", target="a")],
        )
        with pytest.raises(ValueError, match="cycle"):
            plan.topological_order()


# =============================================================================
# Performance benchmark (issue #252)
# =============================================================================


class TestTopologicalOrderPerformance:
    """Verify O(V + E) complexity for large plans.

    A 1000-step linear DAG should complete in < 100ms.
    The old O(N²) implementation would take seconds.
    """

    def test_1000_step_linear_chain(self) -> None:
        """1000-step linear chain must complete in < 100ms."""
        n = 1000
        step_ids = [f"s{i}" for i in range(n)]
        steps = [_make_step(sid) for sid in step_ids]
        edges = [
            Edge(source=step_ids[i], target=step_ids[i + 1])
            for i in range(n - 1)
        ]
        plan = Gameplan(name="chain-1000", steps=steps, edges=edges)

        start = time.perf_counter()
        ordered = plan.topological_order()
        elapsed_ms = (time.perf_counter() - start) * 1000

        # Verify correctness first
        assert [s.id for s in ordered] == step_ids

        # Performance assertion: must be < 100ms
        assert elapsed_ms < 100, f"took {elapsed_ms:.1f}ms, expected < 100ms"

    def test_1000_step_sparse_dag(self) -> None:
        """1000-step sparse DAG (each node has ~2 edges) must be fast."""
        n = 1000
        step_ids = [f"s{i}" for i in range(n)]
        steps = [_make_step(sid) for sid in step_ids]
        # Sparse DAG: each node depends on previous 2 nodes
        edges: list[Edge] = []
        for i in range(2, n):
            edges.append(Edge(source=step_ids[i - 2], target=step_ids[i]))
            edges.append(Edge(source=step_ids[i - 1], target=step_ids[i]))

        plan = Gameplan(name="sparse-dag-1000", steps=steps, edges=edges)

        start = time.perf_counter()
        ordered = plan.topological_order()
        elapsed_ms = (time.perf_counter() - start) * 1000

        # Verify correctness: all steps present, source before targets
        ordered_ids = [s.id for s in ordered]
        assert set(ordered_ids) == set(step_ids)
        for e in edges:
            assert ordered_ids.index(e.source) < ordered_ids.index(e.target)

        # Performance: must be < 100ms even with 2*N edges
        assert elapsed_ms < 100, f"took {elapsed_ms:.1f}ms, expected < 100ms"


# =============================================================================
# Edge cases
# =============================================================================


class TestTopologicalOrderEdgeCases:
    """Edge cases for topological_order."""

    def test_empty_plan(self) -> None:
        plan = Gameplan(name="empty", steps=[], edges=[])
        assert plan.topological_order() == []

    def test_single_step(self) -> None:
        plan = Gameplan(name="single", steps=[_make_step("a")], edges=[])
        assert [s.id for s in plan.topological_order()] == ["a"]

    def test_disconnected_components(self) -> None:
        """Two separate chains run in declared order, each chain respects order."""
        plan = Gameplan(
            name="disconnected",
            steps=[
                _make_step("a1"),
                _make_step("a2"),
                _make_step("b1"),
                _make_step("b2"),
            ],
            edges=[
                Edge(source="a1", target="a2"),
                Edge(source="b1", target="b2"),
            ],
        )
        ordered = [s.id for s in plan.topological_order()]
        # Each chain's order is preserved
        assert ordered.index("a1") < ordered.index("a2")
        assert ordered.index("b1") < ordered.index("b2")

    def test_all_deferred_steps(self) -> None:
        """All steps deferred: they still respect topological order."""
        plan = Gameplan(
            name="all-defer",
            steps=[
                _make_step("a", defer=True),
                _make_step("b", defer=True),
                _make_step("c", defer=True),
            ],
            edges=[
                Edge(source="a", target="b"),
                Edge(source="b", target="c"),
            ],
        )
        ordered = [s.id for s in plan.topological_order()]
        # Declared order still preserved within deferred steps
        assert ordered == ["a", "b", "c"]
        # And they're all deferred
        assert all(s.defer for s in plan.topological_order())
