"""Tests for v1-dag-execution: Gameplan edge parsing, validation,
and topological order. See openspec/changes/v1-dag-execution/ for
the spec. These tests do NOT exercise the runner (which is integration-
tested via the existing tests/test_runner.py); they cover the
data shape and the topological_order helper, which is the only
new code the runner calls.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from gameplan.plan import Edge, Gameplan, Step


# A minimal set of registered steps/profiles that satisfy validate()
# for any plan we build. The actual step names don't matter for
# these tests — we just need validate() to pass so we can focus on
# edge behavior.
REGISTERED_STEPS = {"fetch_issue", "do_attempt_fix", "do_validate_fix", "do_create_pr", "noop"}
REGISTERED_PROFILES = set()


def _make_step(id: str, name: str = "noop", defer: bool = False) -> Step:
    return Step(id=id, step=name, defer=defer)


def _write_plan(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "plan.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return path


# =============================================================================
# Edge.from_yaml
# =============================================================================


class TestEdgeFromYaml:
    def test_parses_source_and_target(self) -> None:
        edge = Edge.from_yaml({"source": "fetch", "target": "code"})
        assert edge.source == "fetch"
        assert edge.target == "code"

    def test_rejects_non_dict(self) -> None:
        with pytest.raises(ValueError, match="must be a dict"):
            Edge.from_yaml("not a dict")  # type: ignore[arg-type]

    def test_defaults_to_empty_string_when_field_missing(self) -> None:
        edge = Edge.from_yaml({})
        assert edge.source == ""
        assert edge.target == ""

    def test_is_frozen(self) -> None:
        edge = Edge(source="a", target="b")
        with pytest.raises(Exception):  # FrozenInstanceError or AttributeError
            edge.source = "c"  # type: ignore[misc]


# =============================================================================
# Gameplan.from_yaml with edges
# =============================================================================


class TestGameplanFromYamlWithEdges:
    def test_loads_edges_field(self, tmp_path: Path) -> None:
        path = _write_plan(
            tmp_path,
            {
                "name": "dag",
                "steps": [
                    {"id": "a", "step": "noop"},
                    {"id": "b", "step": "noop"},
                ],
                "edges": [
                    {"source": "a", "target": "b"},
                ],
            },
        )
        plan = Gameplan.from_yaml(path)
        assert len(plan.edges) == 1
        assert plan.edges[0] == Edge(source="a", target="b")

    def test_loads_plan_without_edges_field(self, tmp_path: Path) -> None:
        # Backward compatibility: a v1 plan with no `edges` key
        # loads with plan.edges == [].
        path = _write_plan(
            tmp_path,
            {
                "name": "linear",
                "steps": [{"id": "a", "step": "noop"}],
            },
        )
        plan = Gameplan.from_yaml(path)
        assert plan.edges == []

    def test_rejects_non_list_edges(self, tmp_path: Path) -> None:
        path = _write_plan(
            tmp_path,
            {
                "name": "bad",
                "steps": [{"id": "a", "step": "noop"}],
                "edges": "not a list",  # type: ignore[list-item]
            },
        )
        with pytest.raises(ValueError, match="edges must be a list"):
            Gameplan.from_yaml(path)


# =============================================================================
# Gameplan.to_yaml with edges
# =============================================================================


class TestGameplanToYamlWithEdges:
    def test_writes_edges_when_present(self) -> None:
        plan = Gameplan(
            name="dag",
            steps=[_make_step("a"), _make_step("b")],
            edges=[Edge(source="a", target="b")],
        )
        out = yaml.safe_load(plan.to_yaml())
        assert "edges" in out
        assert out["edges"] == [{"source": "a", "target": "b"}]

    def test_omits_edges_when_empty(self) -> None:
        # Backward-compat: a plan with no edges round-trips without
        # an `edges:` key in the YAML.
        plan = Gameplan(name="linear", steps=[_make_step("a")])
        out = yaml.safe_load(plan.to_yaml())
        assert "edges" not in out

    def test_round_trips_edges(self) -> None:
        original = Gameplan(
            name="dag",
            steps=[_make_step("a"), _make_step("b"), _make_step("c")],
            edges=[
                Edge(source="a", target="b"),
                Edge(source="b", target="c"),
            ],
        )
        text = original.to_yaml()
        reloaded = Gameplan.from_yaml(_write_plan_for_text(text))
        assert reloaded.edges == original.edges


def _write_plan_for_text(text: str) -> Path:
    import tempfile
    f = tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False)
    f.write(text)
    f.close()
    return Path(f.name)


# =============================================================================
# Gameplan.validate — edge checks
# =============================================================================


class TestGameplanValidateEdges:
    def test_unknown_source_id(self) -> None:
        plan = Gameplan(
            name="bad",
            steps=[_make_step("a")],
            edges=[Edge(source="missing", target="a")],
        )
        errs = plan.validate(REGISTERED_STEPS, REGISTERED_PROFILES)
        assert any("missing" in e and "source" in e for e in errs)

    def test_unknown_target_id(self) -> None:
        plan = Gameplan(
            name="bad",
            steps=[_make_step("a")],
            edges=[Edge(source="a", target="missing")],
        )
        errs = plan.validate(REGISTERED_STEPS, REGISTERED_PROFILES)
        assert any("missing" in e and "target" in e for e in errs)

    def test_self_loop_rejected(self) -> None:
        plan = Gameplan(
            name="bad",
            steps=[_make_step("a")],
            edges=[Edge(source="a", target="a")],
        )
        errs = plan.validate(REGISTERED_STEPS, REGISTERED_PROFILES)
        assert any("self-loop" in e for e in errs)

    def test_duplicate_edge_rejected(self) -> None:
        plan = Gameplan(
            name="bad",
            steps=[_make_step("a"), _make_step("b")],
            edges=[
                Edge(source="a", target="b"),
                Edge(source="a", target="b"),
            ],
        )
        errs = plan.validate(REGISTERED_STEPS, REGISTERED_PROFILES)
        assert any("duplicate" in e for e in errs)

    def test_two_node_cycle_rejected(self) -> None:
        plan = Gameplan(
            name="bad",
            steps=[_make_step("a"), _make_step("b")],
            edges=[
                Edge(source="a", target="b"),
                Edge(source="b", target="a"),
            ],
        )
        errs = plan.validate(REGISTERED_STEPS, REGISTERED_PROFILES)
        assert any("cycle" in e for e in errs)

    def test_three_node_cycle_rejected(self) -> None:
        plan = Gameplan(
            name="bad",
            steps=[_make_step("a"), _make_step("b"), _make_step("c")],
            edges=[
                Edge(source="a", target="b"),
                Edge(source="b", target="c"),
                Edge(source="c", target="b"),
            ],
        )
        errs = plan.validate(REGISTERED_STEPS, REGISTERED_PROFILES)
        assert any("cycle" in e for e in errs)

    def test_no_edges_trivially_passes(self) -> None:
        plan = Gameplan(name="linear", steps=[_make_step("a"), _make_step("b")])
        errs = plan.validate(REGISTERED_STEPS, REGISTERED_PROFILES)
        assert errs == []

    def test_valid_dag_passes(self) -> None:
        plan = Gameplan(
            name="dag",
            steps=[_make_step("a"), _make_step("b"), _make_step("c")],
            edges=[
                Edge(source="a", target="b"),
                Edge(source="b", target="c"),
            ],
        )
        errs = plan.validate(REGISTERED_STEPS, REGISTERED_PROFILES)
        assert errs == [], f"expected no errors, got {errs}"


# =============================================================================
# Gameplan.topological_order
# =============================================================================


class TestTopologicalOrder:
    def test_no_edges_returns_declared_order(self) -> None:
        plan = Gameplan(
            name="linear",
            steps=[_make_step("a"), _make_step("b"), _make_step("c")],
        )
        ordered = [s.id for s in plan.topological_order()]
        assert ordered == ["a", "b", "c"]

    def test_diamond_order(self) -> None:
        # a -> b, a -> c, b -> d, c -> d. Expected: a, then b|c, then d.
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
        assert set(ordered[1:3]) == {"b", "c"}

    def test_deferred_step_runs_last(self) -> None:
        # a -> b -> c, with c defer: true. Even if the edge forces
        # c to come after b, the deferred rule puts c at the end
        # of the order, and the pr-like behavior runs c last.
        plan = Gameplan(
            name="defer",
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
        # And c is the only deferred step.
        assert plan.topological_order()[-1].defer is True

    def test_unreachable_step_still_runs(self) -> None:
        # "dead-end" has no incoming edge. It runs in declared
        # order; the runner still visits it even though the graph
        # doesn't reference it.
        plan = Gameplan(
            name="partial",
            steps=[
                _make_step("main"),
                _make_step("side"),
                _make_step("dead-end"),
            ],
            edges=[
                Edge(source="main", target="side"),
            ],
        )
        ordered = [s.id for s in plan.topological_order()]
        # All three steps are visited; the order is deterministic
        # (declared list, with main -> side enforced).
        assert set(ordered) == {"main", "side", "dead-end"}
        assert ordered.index("main") < ordered.index("side")

    def test_cyclic_plan_raises(self) -> None:
        # Defensive: caller is supposed to validate() first. If
        # we get here with a cycle, we raise rather than hang.
        plan = Gameplan(
            name="cycle",
            steps=[_make_step("a"), _make_step("b")],
            edges=[
                Edge(source="a", target="b"),
                Edge(source="b", target="a"),
            ],
        )
        with pytest.raises(ValueError, match="cycle"):
            plan.topological_order()

    def test_aac_default_shape_runs_in_declared_order(self) -> None:
        # The example-default plan has no `edges` field. The runner
        # walks it in declared order: fetch, code, validate, pr.
        plan = Gameplan(
            name="example-default",
            steps=[
                _make_step("fetch", name="fetch_issue"),
                _make_step("code", name="do_attempt_fix"),
                _make_step("validate", name="do_validate_fix"),
                _make_step("pr", name="do_create_pr", defer=True),
            ],
        )
        ordered = [s.id for s in plan.topological_order()]
        assert ordered == ["fetch", "code", "validate", "pr"]
        assert plan.topological_order()[-1].id == "pr"
        assert plan.topological_order()[-1].defer is True
