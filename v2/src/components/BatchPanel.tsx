/**
 * BatchPanel — live progress for batch planning / batch running.
 *
 * Subscribes to the snapshot events and queries current status on
 * mount (so navigating away and back shows the in-flight batch).
 * Renders one row per issue with its stage/status and message.
 */

import { useEffect, useState } from "react";
import { listen } from "@tauri-apps/api/event";

import {
  BATCH_PLAN_DONE_EVENT,
  BATCH_PLAN_EVENT,
  BATCH_RUN_DONE_EVENT,
  BATCH_RUN_EVENT,
  batchPlanStatus,
  batchRunStatus,
  type BatchPlanState,
  type BatchRunState,
} from "../lib/batchLoader";

export function BatchPanel({ onPlanDone }: { onPlanDone?: () => void }) {
  const [plan, setPlan] = useState<BatchPlanState | null>(null);
  const [run, setRun] = useState<BatchRunState | null>(null);

  useEffect(() => {
    let cancelled = false;
    const unlisteners: Array<() => void> = [];
    batchPlanStatus()
      .then((s) => {
        if (!cancelled && s.issues.length > 0) setPlan(s);
      })
      .catch(() => {});
    batchRunStatus()
      .then((s) => {
        if (!cancelled && s.issues.length > 0) setRun(s);
      })
      .catch(() => {});
    listen<BatchPlanState>(BATCH_PLAN_EVENT, (e) => setPlan(e.payload))
      .then((u) => unlisteners.push(u))
      .catch(() => {});
    listen<BatchPlanState>(BATCH_PLAN_DONE_EVENT, (e) => {
      setPlan(e.payload);
      onPlanDone?.();
    })
      .then((u) => unlisteners.push(u))
      .catch(() => {});
    listen<BatchRunState>(BATCH_RUN_EVENT, (e) => setRun(e.payload))
      .then((u) => unlisteners.push(u))
      .catch(() => {});
    listen<BatchRunState>(BATCH_RUN_DONE_EVENT, (e) => setRun(e.payload))
      .then((u) => unlisteners.push(u))
      .catch(() => {});
    return () => {
      cancelled = true;
      for (const u of unlisteners) u();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (!plan && !run) return null;

  return (
    <div
      className="space-y-3 rounded border border-border bg-background p-3"
      data-testid="batch-panel"
    >
      {plan ? (
        <div data-testid="batch-plan-section">
          <p className="mb-1 text-sm font-semibold">
            batch planning{" "}
            <span className={plan.running ? "text-sky-300" : "text-green-400"}>
              {plan.running ? "running…" : "done"}
            </span>
          </p>
          <ul className="space-y-0.5">
            {plan.issues.map((i) => (
              <li
                key={`${i.repo}#${i.number}`}
                className="flex gap-2 text-xs"
                data-testid="batch-plan-row"
              >
                <span className="font-mono">
                  {i.repo}#{i.number}
                </span>
                <span
                  className={
                    i.stage === "failed"
                      ? "text-red-400"
                      : i.stage === "planned"
                        ? "text-green-400"
                        : "text-sky-300"
                  }
                  data-testid="batch-plan-stage"
                >
                  {i.stage}
                </span>
                <span className="truncate text-muted-foreground">{i.message}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {run ? (
        <div data-testid="batch-run-section">
          <p className="mb-1 text-sm font-semibold">
            batch running{" "}
            <span className="text-muted-foreground">plan {run.plan}</span>{" "}
            <span className={run.running ? "text-sky-300" : "text-green-400"}>
              {run.running ? "running…" : "done"}
            </span>
          </p>
          <ul className="space-y-0.5">
            {run.issues.map((i) => (
              <li
                key={`${i.repo}#${i.number}`}
                className="flex gap-2 text-xs"
                data-testid="batch-run-row"
              >
                <span className="font-mono">
                  {i.repo}#{i.number}
                </span>
                {i.phase > 0 ? (
                  <span className="text-muted-foreground">p{i.phase}</span>
                ) : null}
                <span
                  className={
                    i.status === "failed" || i.status === "timeout"
                      ? "text-red-400"
                      : i.status === "completed"
                        ? "text-green-400"
                        : "text-sky-300"
                  }
                  data-testid="batch-run-status"
                >
                  {i.status}
                </span>
                <span className="truncate text-muted-foreground">{i.message}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
