/**
 * openspecSpec -- typed wrappers around the long-term capability
 * spec Tauri commands (step 5 of the planning-workflow gap).
 *
 * The Rust side (`v2/src-tauri/src/openspec.rs`) walks
 * `<repo>/openspec/specs/<capability>/{spec,delta,tasks}.md`
 * directly, with no subprocess, so the spec-detail route can
 * render raw markdown even when the vendored CLI is missing.
 *
 * Two commands are exposed:
 *   - `openspec_read_spec(capability)` returns the body of a
 *     single spec plus any sibling delta.md / tasks.md.
 *   - `openspec_list_specs()` returns the list of capabilities
 *     with `has_delta` / `has_tasks` flags and an mtime.
 *
 * The same `SpecSummary` shape ships in the `openspec_tick`
 * payload (`v2/src/lib/openspecTick.ts`); this module re-uses
 * the same interface by re-exporting it from there so callers
 * can `import { SpecSummary } from "./openspecSpec"` without
 * pulling in the tick machinery.
 */

import { invoke } from "@tauri-apps/api/core";

import type { SpecSummary } from "./openspecTick";

// Re-export so consumers can import either `SpecSummary` or the
// generic types from a single place. The tick payload and the
// standalone list command return the same shape.
export type { SpecSummary };

/**
 * Body returned by `openspec_read_spec`. The route renders the
 * spec markdown by default; clicking the `Delta` / `Tasks` tabs
 * swaps in `delta_md` / `tasks_md` (when present).
 *
 * `exists` distinguishes "this capability has never been
 * archived" (a legitimate 404 outcome) from "we couldn't read
 * the file for an I/O reason" (`error` set). The route renders
 * an empty-state in the first case and a red error banner in
 * the second.
 */
export interface SpecDoc {
  capability: string;
  spec_md: string;
  /** None when the sibling `delta.md` doesn't exist on disk. */
  delta_md: string | null;
  /** None when the sibling `tasks.md` doesn't exist on disk. */
  tasks_md: string | null;
  /** False only when `spec.md` itself doesn't exist. */
  exists: boolean;
  /** Set on I/O errors (permission denied, etc.) -- the route
   * surfaces this as a red banner. */
  error: string | null;
}

// =============================================================================
// Wrappers
// =============================================================================

/**
 * Read a single capability spec from disk.
 *
 * @param capability The capability directory name (e.g. "tauri-openspec-bridge").
 *   Validated against path-traversal rules on the Rust side; passing `..` or
 *   a `/` yields `Err("invalid capability name: ...")`.
 */
export async function readSpec(capability: string): Promise<SpecDoc> {
  return invoke<SpecDoc>("openspec_read_spec", { capability });
}

/**
 * List every long-term capability under `<repo>/openspec/specs/`.
 * Sorted alphabetically on the Rust side for deterministic render
 * order across ticks.
 */
export async function listSpecs(): Promise<SpecSummary[]> {
  return invoke<SpecSummary[]>("openspec_list_specs");
}
