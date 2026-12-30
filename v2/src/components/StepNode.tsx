/**
 * StepNode — single step node in the DAG editor canvas.
 *
 * Two render modes:
 * - CARD (default): the full step card with profile picker.
 * - ROUTER DOT: steps with a fixed verdict vocabulary (see
 *   STEP_OUTPUT_PORTS — e.g. do_validate_fix, do_merge_pr today)
 *   render as a compact dot with one labeled output port per
 *   verdict. Dragging from a port creates an edge already
 *   conditioned on that verdict — no menus, the routing is visible
 *   in the flow.

 * Note: do_jev_classify is NOT in STEP_OUTPUT_PORTS because its
 *   outcome vocabulary is data-driven (depends on jev_criteria /
 *   jev_levels in the step's state) and varies per plan. The DAG
 *   editor treats it as a CARD with one outcome port that the
 *   operator wires up by editing the step's state fields.
 *
 * The node is a controlled component: the parent owns the step's
 * fields and reacts to onProfileAdd / onProfileRemove via callbacks.
 */

import { Handle, Position, type NodeProps } from "reactflow";

import type { PlanStep } from "../lib/types";
import { ProfilePicker } from "./ProfilePicker";

/**
 * Steps with a fixed set of routing outcomes. Each port id is
 * `out-<condition>`; PlanCanvas maps it to the edge condition.
 */
export const STEP_OUTPUT_PORTS: Record<string, string[]> = {
  // Removed: do_classify_change — superseded by do_jev_classify
  // (cheaper, faster, calibrated confidence, structured enum).
  // See 1d806f6 for the migration rationale.
  do_validate_fix: ["success", "rejected"],
  do_merge_pr: ["merged", "conflicting"],
};

/** Map a React Flow source-handle id to an edge condition. */
export function conditionFromHandle(
  sourceHandle: string | null | undefined,
): string | undefined {
  if (sourceHandle && sourceHandle.startsWith("out-")) {
    return sourceHandle.slice(4);
  }
  return undefined;
}

interface StepNodeData {
  step: PlanStep;
  onProfileAdd: (stepId: string, profile: string) => void;
  onProfileRemove: (stepId: string, profile: string) => void;
  onDelete: (stepId: string) => void;
}

function RouterDot({ data }: { data: StepNodeData }) {
  const { step, onDelete } = data;
  const ports = STEP_OUTPUT_PORTS[step.step] ?? [];
  return (
    <div
      className="relative flex flex-col items-center"
      data-testid="step-node"
      data-step-id={step.id}
      data-router="true"
    >
      <Handle type="target" position={Position.Top} className="!bg-slate-500" />
      <div
        className="flex h-20 w-20 items-center justify-center rounded-full border-2 border-amber-500/70 bg-card text-center shadow-md"
        title={`${step.step} — drag from a verdict port to route`}
      >
        <span className="px-1 text-[10px] font-bold leading-tight text-amber-200" data-testid="step-node-id">
          {step.id}
        </span>
      </div>
      <button
        type="button"
        className="nodrag absolute -right-1 -top-1 rounded-full bg-secondary px-1.5 text-xs text-muted-foreground hover:text-red-300"
        title="Delete this step (also removes its edges)"
        onClick={() => onDelete(step.id)}
        data-testid="step-node-delete"
      >
        ×
      </button>
      <div className="mt-1 text-[10px] text-muted-foreground" data-testid="step-node-class">
        {step.profiles[0] ?? step.step}
      </div>
      {/* One labeled source port per verdict, fanned along the
          bottom edge of the dot. */}
      {ports.map((cond, i) => {
        const leftPct = ports.length === 1 ? 50 : 20 + (60 * i) / (ports.length - 1);
        return (
          <div key={cond}>
            <Handle
              type="source"
              id={`out-${cond}`}
              position={Position.Bottom}
              className="!bg-amber-500"
              style={{ left: `${leftPct}%` }}
              data-testid={`router-port-${cond}`}
            />
            <span
              className="pointer-events-none absolute text-[9px] text-amber-300/80"
              style={{ left: `${leftPct}%`, bottom: -16, transform: "translateX(-50%)" }}
            >
              {cond}
            </span>
          </div>
        );
      })}
    </div>
  );
}

export function StepNode({ data }: NodeProps<StepNodeData>) {
  const { step, onProfileAdd, onProfileRemove, onDelete } = data;
  if (STEP_OUTPUT_PORTS[step.step]) {
    return <RouterDot data={data} />;
  }
  return (
    <div
      className="rounded border border-border bg-card px-4 py-2 text-foreground shadow-md w-72"
      data-testid="step-node"
      data-step-id={step.id}
    >
      <Handle type="target" position={Position.Top} className="!bg-slate-500" />
      <div className="flex items-start justify-between">
        <div className="font-bold text-base" data-testid="step-node-id">
          {step.id}
          {step.defer ? (
            <span
              className="ml-2 rounded bg-yellow-600/30 px-1.5 py-0.5 align-middle text-[10px] font-semibold text-yellow-300"
              title="Deferred: this step runs after all non-deferred steps complete (post-fix for #68)."
              data-testid="step-node-defer-badge"
            >
              deferred
            </span>
          ) : null}
        </div>
        <button
          type="button"
          className="nodrag -mr-1 -mt-1 rounded px-1 text-sm text-muted-foreground hover:bg-secondary hover:text-red-300"
          title="Delete this step (also removes its edges)"
          onClick={() => onDelete(step.id)}
          data-testid="step-node-delete"
        >
          ×
        </button>
      </div>
      <div className="text-xs text-muted-foreground" data-testid="step-node-class">
        {step.step}
      </div>
      <div className="mt-2" data-testid="step-node-profiles">
        {step.profiles.length === 0 && (
          <span className="text-xs text-muted-foreground">(no profile)</span>
        )}
        <ProfilePicker
          selected={step.profiles}
          onAdd={(p) => onProfileAdd(step.id, p)}
          onRemove={(p) => onProfileRemove(step.id, p)}
        />
      </div>
      <Handle type="source" position={Position.Bottom} className="!bg-slate-500" />
    </div>
  );
}
