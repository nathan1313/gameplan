/**
 * planLoader — TypeScript wrapper for the Tauri filesystem API.
 *
 * Four functions the React UI calls instead of raw `invoke`:
 *   - loadPlan(name): read a plan YAML and parse it into a Plan.
 *   - savePlan(name, plan): serialize a Plan to YAML and write it
 *     via `write_plan`. The TS-side dump. Drops unknown top-level
 *     keys (v1 limitation).
 *   - savePlanMerged(name, plan): send the Plan to the Rust
 *     `save_plan` command, which merges into the existing file
 *     and preserves any top-level keys the GUI doesn't know about
 *     (e.g. `version: 2`, `author: foo`). Use this for editor
 *     saves.
 *   - listPlans(): list all plan basenames.
 *
 * The Rust side (src-tauri/src/commands.rs) implements the matching
 * Tauri commands. This module is pure TypeScript (no React imports)
 * so it unit-tests in a node/jsdom environment without a browser.
 */

import { invoke } from "@tauri-apps/api/core";
import yaml from "js-yaml";

import type { Plan } from "./types";

/**
 * Load a plan by name and return the parsed Plan object.
 *
 * Throws on YAML parse errors or when the underlying Tauri command
 * fails (e.g. the file does not exist).
 */
export async function loadPlan(name: string): Promise<Plan> {
  if (!name) {
    throw new Error("loadPlan: name is required");
  }
  const raw = await invoke<string>("read_plan", { name });
  const parsed = yaml.load(raw);
  if (typeof parsed !== "object" || parsed === null) {
    throw new Error(`loadPlan: ${name} did not parse to an object`);
  }
  // js-yaml returns a plain object; cast via the Plan type. We
  // trust the Rust side to have written valid YAML.
  return parsed as Plan;
}

/**
 * Serialize a Plan and write it to disk via the Tauri write_plan
 * command. The Rust side handles path-traversal protection.
 *
 * @deprecated Prefer savePlanMerged — it preserves unknown
 * top-level keys (forward-compat with future v1 fields).
 */
export async function savePlan(name: string, plan: Plan): Promise<void> {
  if (!name) {
    throw new Error("savePlan: name is required");
  }
  const contents = yaml.dump(plan, { lineWidth: 100, noRefs: true });
  await invoke<void>("write_plan", { name, contents });
}

/**
 * Save a Plan via the Rust `save_plan` command, which merges the
 * incoming Plan's known keys (name, description, steps, edges)
 * into the existing file and preserves any other top-level keys.
 *
 * This is what the Editor calls. v3-dag-drag-to-connect.
 */
export async function savePlanMerged(name: string, plan: Plan): Promise<void> {
  if (!name) {
    throw new Error("savePlanMerged: name is required");
  }
  // The Plan interface may include extra fields; serde_json
  // accepts them as part of the Value. We pass the whole object.
  await invoke<void>("save_plan", { name, plan });
}

/**
 * List all plan basenames (no .yaml extension), sorted alphabetically.
 * The Rust side returns them sorted; this is a thin pass-through.
 */
export async function listPlans(): Promise<string[]> {
  return await invoke<string[]>("list_plans");
}

/** Profile → plans that reference it (for the usage display). */
export async function planUsage(): Promise<Record<string, string[]>> {
  return await invoke<Record<string, string[]>>("plan_usage");
}

/**
 * List the v1 step registry via the Tauri list_step_types command
 * (which shells out to `gameplan step list --json`). The editor's
 * add-step palette populates from this so the GUI stays in sync
 * with the v1 registry.
 */
export async function listStepTypes(): Promise<string[]> {
  return await invoke<string[]>("list_step_types");
}

/**
 * One example pipeline shipped with the wheel / source repo.
 * Returned by `listExamplePlans` so the "Import from library"
 * panel can render it. Matches the Rust-side ExamplePlan struct.
 */
export interface ExamplePlan {
  /** Plan name without `.yaml` extension. */
  name: string;
  /** Absolute path on disk where this example lives. */
  path: string;
  /** One-line summary from the first `# comment` line, "" if none. */
  summary: string;
}

/**
 * List all example pipelines shipped in the wheel / source repo.
 * Returns [] when no examples/pipelines/ directory is reachable.
 * The GUI's "Import from library" panel renders the result.
 */
export async function listExamplePlans(): Promise<ExamplePlan[]> {
  return await invoke<ExamplePlan[]>("list_example_plans");
}

/**
 * Copy one example pipeline into the operator's running plans dir.
 * If a file with the same name already exists, the call fails
 * unless `force=true` is passed. Returns the absolute path of the
 * copied file.
 */
export async function importExamplePlan(
  name: string,
  force = false,
): Promise<string> {
  return await invoke<string>("import_example_plan", { name, force });
}
