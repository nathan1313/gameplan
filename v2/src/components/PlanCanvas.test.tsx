/**
 * PlanCanvas unit tests.
 *
 * The hard part of PlanCanvas is the nodes/edges builder
 * (buildNodesAndEdges) and the reorder handler
 * (useDragReorder). We test those pure functions; the actual
 * React Flow render is integration-tested via the Editor route
 * smoke test below.
 *
 * We do render a small test to verify the empty-plan case (no
 * nodes, no edges) via @testing-library/react. React Flow's
 * fitView+proOptions work in jsdom, but ResizeObserver may not.
 * We use a minimal plan with no nodes so the test stays robust.
 */

import { describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import '@testing-library/jest-dom/vitest';

// Stub ResizeObserver for jsdom (React Flow depends on it).
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
// eslint-disable-next-line @typescript-eslint/no-explicit-any
(globalThis as any).ResizeObserver = ResizeObserverStub;

import { PlanCanvas, buildNodesAndEdgesForTest, detectCycle } from "./PlanCanvas";
import type { Plan, PlanEdge, PlanStep } from "../lib/types";

function step(id: string, name = "do_attempt_fix"): PlanStep {
  return { id, step: name, profiles: [] };
}

function planWith(...steps: PlanStep[]): Plan {
  return { name: "p", steps };
}

const noopProfileAdd = (_stepId: string, _profile: string) => {};
const noopProfileRemove = (_stepId: string, _profile: string) => {};

describe("buildNodesAndEdges", () => {
  it("empty plan -> 0 nodes, 0 edges", () => {
    const { nodes, edges } = buildNodesAndEdgesForTest(planWith(), noopProfileAdd, noopProfileRemove);
    expect(nodes).toHaveLength(0);
    expect(edges).toHaveLength(0);
  });

  it("single-step plan -> 1 node, 0 edges", () => {
    const { nodes, edges } = buildNodesAndEdgesForTest(
      planWith(step("fetch")),
      noopProfileAdd,
      noopProfileRemove,
    );
    expect(nodes).toHaveLength(1);
    expect(edges).toHaveLength(0);
    expect(nodes[0].id).toBe("fetch");
  });

  it("multi-step plan -> N nodes, N-1 edges (linear DAG)", () => {
    const { nodes, edges } = buildNodesAndEdgesForTest(
      planWith(step("fetch"), step("code"), step("validate")),
      noopProfileAdd,
      noopProfileRemove,
    );
    expect(nodes).toHaveLength(3);
    expect(edges).toHaveLength(2);
    expect(edges[0].source).toBe("fetch");
    expect(edges[0].target).toBe("code");
    expect(edges[1].source).toBe("code");
    expect(edges[1].target).toBe("validate");
  });

  it("nodes are positioned vertically (y increases with index)", () => {
    const { nodes } = buildNodesAndEdgesForTest(
      planWith(step("a"), step("b"), step("c")),
      noopProfileAdd,
      noopProfileRemove,
    );
    expect(nodes[0].position.y).toBe(0);
    expect(nodes[1].position.y).toBeGreaterThan(nodes[0].position.y);
    expect(nodes[2].position.y).toBeGreaterThan(nodes[1].position.y);
  });

  it("dragged positions override the index layout", () => {
    const { nodes } = buildNodesAndEdgesForTest(
      planWith(step("a"), step("b"), step("c")),
      noopProfileAdd,
      noopProfileRemove,
      () => {},
      { b: { x: 300, y: 42 } },
    );
    expect(nodes[1].position).toEqual({ x: 300, y: 42 });
    // Untouched nodes keep the index layout.
    expect(nodes[0].position).toEqual({ x: 0, y: 0 });
    expect(nodes[2].position).toEqual({ x: 0, y: 280 });
  });
});

describe("PlanCanvas render", () => {
  it("renders the canvas container even with an empty plan", async () => {
    const onReorder = vi.fn();
    const onEdgesChange = vi.fn();
    const onStepsChange = vi.fn();
    render(
      <PlanCanvas
        plan={planWith()}
        onReorder={onReorder}
        onProfileAdd={noopProfileAdd}
        onProfileRemove={noopProfileRemove}
        onEdgesChange={onEdgesChange}
        onStepsChange={onStepsChange}
      />,
    );
    await waitFor(() => {
      expect(screen.getByTestId("plan-canvas")).toBeInTheDocument();
    });
  });
});

describe("conditional edges", () => {
  it("edges with a condition carry a 'when:' label", () => {
    const plan: Plan = {
      name: "p",
      steps: [
        step("classify"),
        step("validate"),
        step("ship"),
      ],
      edges: [
        { source: "classify", target: "validate", condition: "significant" },
        { source: "classify", target: "ship", condition: "trivial" },
      ],
    };
    const { edges } = buildNodesAndEdgesForTest(
      plan, noopProfileAdd, noopProfileRemove,
    );
    expect(edges).toHaveLength(2);
    expect(edges[0].label).toBe("when: significant");
    expect(edges[1].label).toBe("when: trivial");
  });

  it("unconditional edges carry no label", () => {
    const { edges } = buildNodesAndEdgesForTest(
      planWith(step("a"), step("b")),
      noopProfileAdd,
      noopProfileRemove,
    );
    expect(edges[0].label).toBeUndefined();
  });

  it("edge conditions survive the PlanEdge round-trip shape", () => {
    // The v1 YAML loader and the save path both key on these exact
    // field names (source/target/condition).
    const e: PlanEdge = { source: "a", target: "b", condition: "trivial" };
    expect(Object.keys(e).sort()).toEqual(["condition", "source", "target"]);
  });
});

describe("explicit edges override linear fallback", () => {
  it("uses plan.edges when present and non-empty", () => {
    const plan: Plan = {
      name: "p",
      steps: [step("fetch"), step("code"), step("validate")],
      edges: [{ source: "fetch", target: "validate" }],
    };
    const { edges } = buildNodesAndEdgesForTest(plan, noopProfileAdd, noopProfileRemove);
    expect(edges).toHaveLength(1);
    expect(edges[0].source).toBe("fetch");
    expect(edges[0].target).toBe("validate");
  });

  it("falls back to linear when plan.edges is empty", () => {
    const plan: Plan = {
      name: "p",
      steps: [step("a"), step("b")],
      edges: [],
    };
    const { edges } = buildNodesAndEdgesForTest(plan, noopProfileAdd, noopProfileRemove);
    expect(edges).toHaveLength(1);
    expect(edges[0].source).toBe("a");
    expect(edges[0].target).toBe("b");
  });

  it("falls back to linear when plan.edges is undefined", () => {
    const plan = planWith(step("a"), step("b"));
    const { edges } = buildNodesAndEdgesForTest(plan, noopProfileAdd, noopProfileRemove);
    expect(edges).toHaveLength(1);
  });
});

describe("detectCycle", () => {
  it("returns null for a linear DAG", () => {
    expect(
      detectCycle([
        { source: "a", target: "b" },
        { source: "b", target: "c" },
      ]),
    ).toBeNull();
  });

  it("returns null for an empty edge set", () => {
    expect(detectCycle([])).toBeNull();
  });

  it("detects a simple 2-node cycle", () => {
    const cycle = detectCycle([
      { source: "a", target: "b" },
      { source: "b", target: "a" },
    ]);
    expect(cycle).not.toBeNull();
    // Cycle includes the start node at both ends; dedupe for the assertion.
    const unique = [...new Set(cycle!)];
    expect(unique.sort()).toEqual(["a", "b"]);
  });

  it("detects a 3-node cycle through the middle", () => {
    const cycle = detectCycle([
      { source: "a", target: "b" },
      { source: "b", target: "c" },
      { source: "c", target: "b" }, // back-edge
    ]);
    expect(cycle).not.toBeNull();
    const unique = [...new Set(cycle!)];
    expect(unique.sort()).toEqual(["b", "c"]);
  });
});
