/**
 * PlanCanvas — React Flow canvas for the DAG editor.
 *
 * Renders one node per Plan step. Edges are derived from
 * `plan.edges[]` if present and non-empty; otherwise the linear
 * fallback applies (i -> i+1).
 *
 * Editing surface (v3-dag-drag-to-connect):
 * - Drag from a node's source handle to another node's target
 *   handle to create an edge. Self-loops and duplicates are
 *   rejected.
 * - Right-click a node or edge for a context menu with a
 *   "Delete" item. Selecting Delete removes the item from
 *   in-memory state.
 * - Press Delete or Backspace while a node/edge is selected
 *   to remove it.
 * - Drag a node to reorder; the parent receives the new steps
 *   via onReorder.
 *
 * The parent owns the Plan; this component is controlled.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ReactFlow,
  Background,
  Controls,
  applyNodeChanges,
  type Edge,
  type Node,
  type NodeTypes,
  type Connection,
  type NodeChange,
  useNodesState,
  useReactFlow,
  ReactFlowProvider,
} from "reactflow";

import type { Plan, PlanEdge, PlanStep } from "../lib/types";
import { StepNode, conditionFromHandle } from "./StepNode";
import { ContextMenu, type ContextMenuItem } from "./ContextMenu";

import "reactflow/dist/style.css";

interface PlanCanvasProps {
  plan: Plan;
  onReorder: (newSteps: PlanStep[]) => void;
  onProfileAdd: (stepId: string, profile: string) => void;
  onProfileRemove: (stepId: string, profile: string) => void;
  /** Notified when the user adds, removes, or replaces an edge. */
  onEdgesChange: (newEdges: PlanEdge[]) => void;
  /** Notified when the user deletes a node (and its incident edges). */
  onStepsChange: (newSteps: PlanStep[]) => void;
}

const NODE_SPACING_X = 0;
const NODE_SPACING_Y = 140;

interface StepNodeData {
  step: PlanStep;
  onProfileAdd: (stepId: string, profile: string) => void;
  onProfileRemove: (stepId: string, profile: string) => void;
  onDelete: (stepId: string) => void;
}

const nodeTypes: NodeTypes = { step: StepNode };

/** Outcome vocabulary offered for conditional edges ("" = always).
 * The runner matches any string; these are the outcomes steps
 * actually emit today. */
const EDGE_CONDITIONS = ["", "trivial", "significant", "success", "rejected", "needs-human"];

/** Compute the effective edges array for the canvas (plan.edges or linear fallback). */
export function effectiveEdges(plan: Plan): PlanEdge[] {
  if (plan.edges && plan.edges.length > 0) return plan.edges;
  if (plan.steps.length < 2) return [];
  return plan.steps.slice(0, -1).map((s, i) => ({
    source: s.id,
    target: plan.steps[i + 1].id,
  }));
}

/** Compute node + edge arrays from a Plan. Public for tests.
 *
 * `positions` carries user-dragged coordinates keyed by step id; a
 * step with no recorded position gets the default vertical index
 * layout (new nodes land below the existing ones). This is what lets
 * drags persist — without it the controlled `nodes` prop rebuilds
 * from index on every plan change and snaps nodes back into a
 * column.
 */
export function buildNodesAndEdgesForTest(
  plan: Plan,
  onProfileAdd: (stepId: string, profile: string) => void,
  onProfileRemove: (stepId: string, profile: string) => void,
  onDelete: (stepId: string) => void = () => {},
  positions?: Record<string, { x: number; y: number }>,
): {
  nodes: Node<StepNodeData>[];
  edges: Edge[];
} {
  const nodes: Node<StepNodeData>[] = plan.steps.map((step, i) => ({
    id: step.id,
    type: "step",
    position: positions?.[step.id] ?? { x: NODE_SPACING_X, y: i * NODE_SPACING_Y },
    data: { step, onProfileAdd, onProfileRemove, onDelete },
    draggable: true,
  }));
  const edges: Edge[] = effectiveEdges(plan).map((e, i) => ({
    id: `e-${e.source}->${e.target}-${i}`,
    source: e.source,
    target: e.target,
    type: "smoothstep",
    animated: false,
    // Conditional edges carry their outcome condition as the label.
    label: e.condition ? `when: ${e.condition}` : undefined,
    labelBgStyle: { fill: "#1e293b" },
    labelStyle: { fill: "#94a3b8", fontSize: 11 },
  }));
  return { nodes, edges };
}

/** Detect a cycle in the given edges; returns the cycle's node ids, or null. */
export function detectCycle(edges: PlanEdge[]): string[] | null {
  const adj = new Map<string, string[]>();
  for (const e of edges) {
    if (!adj.has(e.source)) adj.set(e.source, []);
    adj.get(e.source)!.push(e.target);
  }
  const WHITE = 0, GRAY = 1, BLACK = 2;
  const color = new Map<string, number>();
  const parent = new Map<string, string | null>();
  let cycleStart: string | null = null;
  let cycleEnd: string | null = null;

  function dfs(u: string): boolean {
    color.set(u, GRAY);
    for (const v of adj.get(u) ?? []) {
      if (color.get(v) === GRAY) {
        cycleStart = v;
        cycleEnd = u;
        return true;
      }
      if (color.get(v) === undefined) {
        parent.set(v, u);
        if (dfs(v)) return true;
      }
    }
    color.set(u, BLACK);
    return false;
  }

  for (const u of adj.keys()) {
    if (color.get(u) === undefined) {
      if (dfs(u)) break;
    }
  }
  if (!cycleStart || !cycleEnd) return null;
  const cycle: string[] = [cycleStart];
  let v: string | null = cycleEnd;
  while (v && v !== cycleStart) {
    cycle.push(v);
    v = parent.get(v) ?? null;
  }
  cycle.push(cycleStart);
  return cycle;
}

interface ContextMenuState {
  x: number;
  y: number;
  kind: "node" | "edge";
  id: string;
}

function PlanCanvasInner({
  plan,
  onReorder,
  onProfileAdd,
  onProfileRemove,
  onEdgesChange,
  onStepsChange,
}: PlanCanvasProps) {
  const { getNodes } = useReactFlow();
  const [contextMenu, setContextMenu] = useState<ContextMenuState | null>(null);

  const handleNodesDelete = useCallback(
    (nodesToDelete: Node[]) => {
      const removedIds = new Set(nodesToDelete.map((n) => n.id));
      // Remove the nodes
      const newSteps = plan.steps.filter((s) => !removedIds.has(s.id));
      // Also remove any edges that touch them
      const newEdges = effectiveEdges(plan).filter(
        (e) => !removedIds.has(e.source) && !removedIds.has(e.target),
      );
      onStepsChange(newSteps);
      onEdgesChange(newEdges);
    },
    [plan, onStepsChange, onEdgesChange],
  );

  const handleNodeDeleteById = useCallback(
    (stepId: string) => handleNodesDelete([{ id: stepId } as Node]),
    [handleNodesDelete],
  );

  // Nodes live in React Flow state (useNodesState) and plan changes
  // sync INTO it. This is the standard controlled pattern: it keeps
  // node object identity stable across plan edits and lets
  // applyNodeChanges handle every change type (position, selection,
  // removal). The earlier derived-nodes approach (rebuild the whole
  // array from the plan on every change) broke React Flow's in-flight
  // interaction tracking — a click mid-connect could leave a node
  // stuck following the cursor, and dropped selection changes made
  // clicks feel "sticky".
  const [flowNodes, setFlowNodes] = useNodesState<StepNodeData>([]);

  useEffect(() => {
    setFlowNodes((prev) => {
      const prevById = new Map(prev.map((n) => [n.id, n]));
      return plan.steps.map((step, i) => {
        const existing = prevById.get(step.id);
        return {
          id: step.id,
          type: "step" as const,
          // Preserve dragged position + selection; new steps get the
          // default index layout below the existing column.
          position: existing?.position ?? { x: NODE_SPACING_X, y: i * NODE_SPACING_Y },
          selected: existing?.selected ?? false,
          data: {
            step,
            onProfileAdd,
            onProfileRemove,
            onDelete: handleNodeDeleteById,
          },
          draggable: true,
        };
      });
    });
  }, [plan, onProfileAdd, onProfileRemove, handleNodeDeleteById, setFlowNodes]);

  // applyNodeChanges handles position + selection + removal; the
  // plan-level effect of a removal (steps/edges) flows through
  // onNodesDelete below.
  const onNodesChange = useCallback(
    (changes: NodeChange[]) => setFlowNodes((ns) => applyNodeChanges(changes, ns)),
    [setFlowNodes],
  );

  const edges = useMemo(() => {
    return effectiveEdges(plan).map((e, i) => ({
      id: `e-${e.source}->${e.target}-${i}`,
      source: e.source,
      target: e.target,
      type: "smoothstep",
      animated: false,
      // Conditional edges carry their outcome condition as the
      // label ("when: <outcome>").
      label: e.condition ? `when: ${e.condition}` : undefined,
      labelBgStyle: { fill: "#1e293b" },
      labelStyle: { fill: "#94a3b8", fontSize: 11 },
    }));
  }, [plan]);

  const nodes = flowNodes;

  const reorder = useCallback(() => {
    const newNodes = getNodes();
    const sorted = [...newNodes].sort((a, b) => a.position.y - b.position.y);
    const order = sorted.map((n) => n.id);
    const byId = new Map(plan.steps.map((s) => [s.id, s]));
    const newSteps: PlanStep[] = [];
    for (const id of order) {
      const step = byId.get(id);
      if (step) newSteps.push(step);
    }
    if (newSteps.length !== plan.steps.length) return;
    onReorder(newSteps);
  }, [plan.steps, getNodes, onReorder]);

  const handleConnect = useCallback(
    (conn: Connection) => {
      if (!conn.source || !conn.target) return;
      // Reject self-loops
      if (conn.source === conn.target) return;
      // A router-dot port carries the condition (out-trivial →
      // "trivial"); plain card handles create unconditional edges.
      const condition = conditionFromHandle(conn.sourceHandle);
      // Reject duplicates: same source+target AND same condition.
      // Same pair with DIFFERENT conditions is legitimate (the
      // whole point of the router dot).
      const current = effectiveEdges(plan);
      if (
        current.some(
          (e) =>
            e.source === conn.source &&
            e.target === conn.target &&
            (e.condition ?? undefined) === condition,
        )
      ) {
        return;
      }
      onEdgesChange([
        ...current,
        { source: conn.source, target: conn.target, condition },
      ]);
    },
    [plan, onEdgesChange],
  );

  const handleEdgesDelete = useCallback(
    (edgesToDelete: Edge[]) => {
      const removed = new Set(edgesToDelete.map((e) => e.id));
      const current = effectiveEdges(plan);
      const next = current.filter((e, i) => !removed.has(`e-${e.source}->${e.target}-${i}`));
      onEdgesChange(next);
    },
    [plan, onEdgesChange],
  );

  // Right-click context menu
  const onNodeContextMenu = useCallback(
    (e: React.MouseEvent, node: Node) => {
      e.preventDefault();
      setContextMenu({ x: e.clientX, y: e.clientY, kind: "node", id: node.id });
    },
    [],
  );
  const onEdgeContextMenu = useCallback(
    (e: React.MouseEvent, edge: Edge) => {
      e.preventDefault();
      setContextMenu({ x: e.clientX, y: e.clientY, kind: "edge", id: edge.id });
    },
    [],
  );

  const contextMenuItems: ContextMenuItem[] = useMemo(() => {
    if (!contextMenu) return [];
    if (contextMenu.kind === "edge") {
      // The edge id encodes its index: e-<source>-><target>-<i>.
      const idx = parseInt(contextMenu.id.split("-").pop() ?? "0", 10);
      const conditionItems: ContextMenuItem[] = EDGE_CONDITIONS.map((c) => ({
        label: c === "" ? "when: (always)" : `when: ${c}`,
        onSelect: () => {
          const current = effectiveEdges(plan);
          const next = current.map((e, i) =>
            i === idx ? { ...e, condition: c === "" ? undefined : c } : e,
          );
          onEdgesChange(next);
          setContextMenu(null);
        },
        testId: `context-menu-condition-${c === "" ? "always" : c}`,
      }));
      return [
        ...conditionItems,
        {
          label: "Delete",
          onSelect: () => {
            handleEdgesDelete([{ id: contextMenu.id } as Edge]);
            setContextMenu(null);
          },
          testId: "context-menu-delete",
        },
      ];
    }
    return [
      // Outgoing-edge conditions, editable FROM THE NODE: right-
      // clicking a step is the natural gesture when authoring a
      // branch ("what are this step's outputs?"). One item per
      // outgoing edge; clicking cycles the condition vocabulary.
      // (The edge's own right-click menu sets it explicitly.)
      ...effectiveEdges(plan)
        .map((e, i) => ({ e, i }))
        .filter(({ e }) => contextMenu.kind === "node" && e.source === contextMenu.id)
        .map(({ e, i }) => {
          const current = e.condition ?? "";
          const nextCond =
            EDGE_CONDITIONS[(EDGE_CONDITIONS.indexOf(current) + 1) % EDGE_CONDITIONS.length];
          return {
            label: `→ ${e.target}: when ${current || "(always)"} — click to change`,
            onSelect: () => {
              const edgesNow = effectiveEdges(plan);
              onEdgesChange(
                edgesNow.map((edge, j) =>
                  j === i
                    ? { ...edge, condition: nextCond === "" ? undefined : nextCond }
                    : edge,
                ),
              );
              setContextMenu(null);
            },
            testId: `context-menu-cycle-condition-${e.target}`,
          };
        }),
      {
        label: "Delete",
        onSelect: () => {
          if (contextMenu.kind === "node") {
            handleNodesDelete([{ id: contextMenu.id } as Node]);
          } else {
            handleEdgesDelete([{ id: contextMenu.id } as Edge]);
          }
          setContextMenu(null);
        },
        testId: "context-menu-delete",
      },
    ];
  }, [contextMenu, handleNodesDelete, handleEdgesDelete, plan, onEdgesChange]);

  return (
    <div
      className="relative h-[600px] w-full rounded border border-border bg-background"
      data-testid="plan-canvas"
    >
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodesChange={onNodesChange}
        onNodeDragStop={reorder}
        onConnect={handleConnect}
        onEdgesDelete={handleEdgesDelete}
        onNodesDelete={handleNodesDelete}
        onNodeContextMenu={onNodeContextMenu}
        onEdgeContextMenu={onEdgeContextMenu}
        onPaneClick={() => setContextMenu(null)}
        fitView
        nodesDraggable
        nodesConnectable
        elementsSelectable
        deleteKeyCode={["Delete", "Backspace"]}
        proOptions={{ hideAttribution: true }}
      >
        <Background color="#334155" gap={20} />
        <Controls showInteractive={false} />
      </ReactFlow>
      {contextMenu && (
        <ContextMenu
          x={contextMenu.x}
          y={contextMenu.y}
          items={contextMenuItems}
          onDismiss={() => setContextMenu(null)}
        />
      )}
    </div>
  );
}

export function PlanCanvas(props: PlanCanvasProps) {
  return (
    <ReactFlowProvider>
      <PlanCanvasInner {...props} />
    </ReactFlowProvider>
  );
}
