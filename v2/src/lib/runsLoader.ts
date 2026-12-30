/**
 * runsLoader — TypeScript wrapper for the Tauri list_runs command.
 *
 * Thin pass-through to the Rust side (see v2/src-tauri/src/commands.rs).
 * The webview calls this via `invoke('list_runs', {limit})` and gets
 * back a typed Run[].
 */

import { invoke } from "@tauri-apps/api/core";
import type { Run } from "./types";

/**
 * List runs from the gameplan SQLite, sorted by started_at DESC.
 * Limited to `limit` rows.
 */
export async function listRuns(limit: number = 50): Promise<Run[]> {
  return await invoke<Run[]>("list_runs", { limit });
}

/**
 * Request cancellation of a running run. Sets the runs row to
 * 'cancel_requested'; the v1 runner exits at the next step boundary
 * with status 'cancelled'. Returns true when a running run was
 * flagged; false when the run is missing or already terminal.
 */
export async function cancelRun(runId: string): Promise<boolean> {
  return await invoke<boolean>("cancel_run", { runId });
}