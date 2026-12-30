/**
 * StepNode.test.tsx — the defer badge is the only nontrivial
 * rendering: it must appear when step.defer is true and be absent
 * otherwise. React Flow's Handle needs a ResizeObserver stub in
 * jsdom (same as PlanCanvas tests).
 */

import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { ReactFlowProvider } from "reactflow";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { StepNode, conditionFromHandle } from "./StepNode";
import type { PlanStep } from "../lib/types";

// jsdom lacks ResizeObserver; React Flow requires it.
beforeEach(() => {
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

afterEach(cleanup);

function renderStep(step: Partial<PlanStep>, onDelete = vi.fn()) {
  const full: PlanStep = {
    id: "s1",
    step: "do_attempt_fix",
    profiles: [],
    ...step,
  };
  return {
    onDelete,
    ...render(
      <ReactFlowProvider>
        <StepNode
          id="n1"
          type="step"
          data={{
            step: full,
            onProfileAdd: vi.fn(),
            onProfileRemove: vi.fn(),
            onDelete,
          }}
          // NodeProps fields React Flow injects; unused by the component.
          selected={false}
          zIndex={0}
          isConnectable={true}
          xPos={0}
          yPos={0}
          dragging={false}
          dragHandle={undefined}
        />
      </ReactFlowProvider>,
    ),
  };
}

describe("StepNode", () => {
  it("shows the deferred badge when step.defer is true", () => {
    renderStep({ defer: true });
    expect(screen.getByTestId("step-node-defer-badge")).toHaveTextContent(
      "deferred",
    );
  });

  it("hides the deferred badge when step.defer is falsy", () => {
    renderStep({});
    expect(screen.queryByTestId("step-node-defer-badge")).toBeNull();
  });

  it("hides the deferred badge when step.defer is false", () => {
    renderStep({ defer: false });
    expect(screen.queryByTestId("step-node-defer-badge")).toBeNull();
  });

  it("the delete button calls onDelete with the step id", () => {
    const onDelete = vi.fn();
    renderStep({ id: "doomed" }, onDelete);
    fireEvent.click(screen.getByTestId("step-node-delete"));
    expect(onDelete).toHaveBeenCalledWith("doomed");
  });
});

describe("RouterDot (verdict steps)", () => {
  // do_classify_change was removed (superseded by do_jev_classify).
  // The remaining router-dot steps are do_validate_fix and do_merge_pr.
  it("do_validate_fix renders as a dot with labeled verdict ports", () => {
    renderStep({ id: "validate", step: "do_validate_fix" });
    const node = screen.getByTestId("step-node");
    expect(node.getAttribute("data-router")).toBe("true");
    expect(screen.getByTestId("router-port-success")).toBeInTheDocument();
    expect(screen.getByTestId("router-port-rejected")).toBeInTheDocument();
    expect(screen.getByText("success")).toBeInTheDocument();
    expect(screen.getByText("rejected")).toBeInTheDocument();
  });

  it("regular steps stay cards (no router ports)", () => {
    renderStep({ id: "code", step: "do_attempt_fix" });
    const node = screen.getByTestId("step-node");
    expect(node.getAttribute("data-router")).toBeNull();
    expect(screen.queryByTestId("router-port-success")).toBeNull();
  });

  it("the router dot's delete button still works", () => {
    const onDelete = vi.fn();
    renderStep({ id: "validate", step: "do_validate_fix" }, onDelete);
    fireEvent.click(screen.getByTestId("step-node-delete"));
    expect(onDelete).toHaveBeenCalledWith("validate");
  });
});

describe("conditionFromHandle", () => {
  it("maps router ports to conditions", () => {
    expect(conditionFromHandle("out-trivial")).toBe("trivial");
    expect(conditionFromHandle("out-significant")).toBe("significant");
  });

  it("plain handles produce unconditional edges", () => {
    expect(conditionFromHandle(undefined)).toBeUndefined();
    expect(conditionFromHandle(null)).toBeUndefined();
    expect(conditionFromHandle("bottom")).toBeUndefined();
  });
});
