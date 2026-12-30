/**
 * batchLoader — typed wrappers for the batch planning/running
 * commands. Progress arrives as full-state snapshot events
 * (replace, never merge); panels can also query status on mount
 * to catch up after a navigation.
 */

import { invoke } from "@tauri-apps/api/core";

export interface BatchIssueRef {
  repo: string;
  number: number;
  /** Execution wave from the phase:N label; 0/undefined = unphased. */
  phase?: number;
}

export interface BatchIssueStatus {
  repo: string;
  number: number;
  /** queued | checkout | change | planning | validating | planned | failed */
  stage: string;
  message: string;
  change_name: string;
}

export interface BatchPlanState {
  running: boolean;
  issues: BatchIssueStatus[];
}

export interface BatchRunIssueStatus {
  repo: string;
  number: number;
  phase: number;
  run_id: string;
  status: string;
  message: string;
}

export interface BatchRunState {
  running: boolean;
  plan: string;
  issues: BatchRunIssueStatus[];
}

export const BATCH_PLAN_EVENT = "batch-plan://progress";
export const BATCH_PLAN_DONE_EVENT = "batch-plan://done";
export const BATCH_RUN_EVENT = "batch-run://progress";
export const BATCH_RUN_DONE_EVENT = "batch-run://done";

export async function batchPlanStart(issues: BatchIssueRef[]): Promise<void> {
  await invoke<void>("batch_plan_start", { issues });
}

export async function batchPlanStatus(): Promise<BatchPlanState> {
  return invoke<BatchPlanState>("batch_plan_status");
}

export async function issuePlanned(
  repo: string,
  number: number,
): Promise<boolean> {
  return invoke<boolean>("issue_planned", { repo, number });
}

export async function batchRunStart(
  issues: BatchIssueRef[],
  plan: string,
): Promise<void> {
  await invoke<void>("batch_run_start", { issues, plan });
}

export async function batchRunStatus(): Promise<BatchRunState> {
  return invoke<BatchRunState>("batch_run_status");
}
