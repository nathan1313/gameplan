/**
 * stepResultsLoader — TypeScript wrapper for the Tauri
 * list_step_results command.
 *
 * Returns every step attempt for a run, oldest first (execution
 * order), including retries. The raw_output field holds the
 * verbatim hermes answer — the primary debugging artifact when a
 * run fails.
 */

import { invoke } from "@tauri-apps/api/core";
import type { StepAttempt } from "./types";

export async function listStepResults(runId: string): Promise<StepAttempt[]> {
  return await invoke<StepAttempt[]>("list_step_results", { runId });
}
