/**
 * Plan / PlanStep types matching the v1 gameplan YAML shape.
 *
 * The v2 React app reads/writes plans via planLoader.ts; the types
 * here are the contract between the loader and the React UI.
 */

export interface PlanStep {
  /** Unique id within the plan. */
  id: string;
  /** Step class name (e.g. "do_attempt_fix", "do_validate_fix"). */
  step: string;
  /** Profile names from ~/.gameplan/profiles/. May be empty. */
  profiles: string[];
  /** Optional outcomes that should trigger a retry. */
  retry_on?: string[];
  /** Optional maximum attempts. */
  max_attempts?: number;
  /** Optional per-step timeout in seconds. */
  timeout?: number;
  /** If true, the step is deferred to a batch-end runner. */
  defer?: boolean;
}

export interface PlanEdge {
  /** Source step id. */
  source: string;
  /** Target step id. */
  target: string;
  /**
   * Optional outcome condition: the edge only activates when the
   * source step's outcome matches (case-insensitive) — e.g.
   * "success" / "rejected" from do_validate_fix, or the
   * `pass`/`fail`/`high`/`medium`/`low` outcomes from do_jev_classify.
   * "success" / "rejected" from the validator. Undefined = always.
   */
  condition?: string;
}

export interface Plan {
  name: string;
  description?: string;
  steps: PlanStep[];
  /**
   * Directed edges between steps. Optional for backward
   * compatibility with v1's linear DAG. If absent or empty, the
   * runtime treats the plan as linear: step i -> step i+1.
   */
  edges?: PlanEdge[];
}

/**
 * A run row from the gameplan SQLite (written by the v1 CLI, read
 * by the Tauri list_runs command in #41).
 *
 * Field names match the Rust Run struct in
 * v2/src-tauri/src/commands.rs.
 */
export interface Run {
  run_id: string;
  project: string;
  ticket_id: number;
  status: string;
  cost_usd: number;
  /** ISO 8601 UTC timestamp. */
  started_at: string;
  /** ISO 8601 UTC timestamp; null if the run is still in progress. */
  ended_at: string | null;
  plan_name: string | null;
  branch: string | null;
  pr_url: string | null;
  error: string | null;
}

/**
 * One step attempt within a run (the step_results table, v1 #50).
 * Field names match the Rust StepAttempt struct in commands.rs.
 */
export interface StepAttempt {
  step_id: string;
  attempt: number;
  outcome: string | null;
  summary: string | null;
  branch: string | null;
  /** The hermes answer verbatim — the primary debugging artifact. */
  raw_output: string | null;
  cost_usd: number;
  ts: string;
}