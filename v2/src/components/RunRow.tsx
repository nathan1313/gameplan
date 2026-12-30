/**
 * RunRow — one row in the runs dashboard.
 *
 * Renders a Run record: truncated run_id, project, ticket_id,
 * status pill, cost, started_at. Truncates run_id to 8 chars
 * (the v1 CLI uses hex run_ids).
 *
 * Running rows get a Cancel button (#79): it flags the runs row
 * 'cancel_requested' via the cancel_run command; the v1 runner
 * exits at the next step boundary. The dashboard's 5s poll picks
 * up the status change automatically.
 */

import { useState } from "react";
import { Link } from "react-router-dom";
import { ask } from "@tauri-apps/plugin-dialog";
import type { Run } from "../lib/types";
import { cancelRun } from "../lib/runsLoader";
import { StatusPill } from "./StatusPill";

interface RunRowProps {
  run: Run;
}

function formatCost(usd: number): string {
  return `$${usd.toFixed(4)}`;
}

function formatStartedAt(iso: string): string {
  // Strip the time portion for compact display: "2026-09-03T12:34:56Z" -> "2026-09-03 12:34"
  // (The full ISO is still in the data attribute for tooltip / detail view.)
  const m = iso.match(/^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/);
  if (m) return `${m[1]} ${m[2]}`;
  return iso;
}

export function RunRow({ run }: RunRowProps) {
  const [cancelling, setCancelling] = useState(false);
  const [cancelError, setCancelError] = useState<string | null>(null);

  const canCancel = run.status === "running";
  const cancelPending = run.status === "cancel_requested";

  async function handleCancel() {
    if (!canCancel || cancelling) return;
    // Tauri's WKWebView silently swallows `window.confirm` dialogs,
    // so route destructive confirmations through the Tauri dialog plugin.
    const confirmed = await ask(
      `Cancel run ${run.run_id.slice(0, 8)}? The runner exits at the next step boundary.`,
      { title: "Cancel run", kind: "warning", okLabel: "Cancel run", cancelLabel: "Keep running" },
    );
    if (!confirmed) return;
    setCancelling(true);
    setCancelError(null);
    try {
      const flagged = await cancelRun(run.run_id);
      if (!flagged) {
        setCancelError("run already finished");
      }
    } catch (e) {
      setCancelError(e instanceof Error ? e.message : String(e));
    } finally {
      setCancelling(false);
    }
  }

  return (
    <tr
      className="border-b border-border hover:bg-card"
      data-testid="run-row"
      data-run-id={run.run_id}
    >
      <td className="px-3 py-2 font-mono text-xs" title={run.run_id}>
        <Link
          to={`/runs/${run.run_id}`}
          className="text-sky-400 hover:underline"
          data-testid="run-detail-link"
        >
          {run.run_id.slice(0, 8)}
        </Link>
      </td>
      <td className="px-3 py-2">{run.project}</td>
      <td className="px-3 py-2">#{run.ticket_id}</td>
      <td className="px-3 py-2">
        <StatusPill status={run.status} />
      </td>
      <td className="px-3 py-2 text-right font-mono">
        {formatCost(run.cost_usd)}
      </td>
      <td className="px-3 py-2 text-xs text-muted-foreground" title={run.started_at}>
        {formatStartedAt(run.started_at)}
      </td>
      <td className="px-3 py-2 text-right">
        {canCancel ? (
          <button
            type="button"
            className="rounded border border-red-700 bg-red-900/30 px-2 py-0.5 text-xs text-red-300 hover:bg-red-900/60 disabled:cursor-not-allowed disabled:opacity-50"
            disabled={cancelling}
            onClick={handleCancel}
            data-testid="cancel-run"
          >
            {cancelling ? "..." : "Cancel"}
          </button>
        ) : cancelPending ? (
          <span
            className="text-xs text-orange-400"
            data-testid="cancel-pending"
          >
            cancelling...
          </span>
        ) : null}
        {cancelError ? (
          <span
            className="ml-2 text-xs text-red-400"
            data-testid="cancel-error"
            title={cancelError}
          >
            {cancelError}
          </span>
        ) : null}
      </td>
    </tr>
  );
}