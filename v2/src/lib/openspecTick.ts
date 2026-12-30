/**
 * openspecTick -- single-call dashboard snapshot.
 *
 * One round-trip to the Rust side collects every "what's there?"
 * probe the dashboard wants to refresh. The polling integration
 * (v2/src/routes/OpenSpec.tsx) fires this every 3 seconds while
 * the /openspec route is mounted.
 *
 * The TypeScript shape mirrors v2/src-tauri/src/commands.rs
 * OpenspecTickPayload exactly. Field-by-field, with serde snake
 * case on the wire as defined by Rust's default.
 *
 * Usage:
 *   const tick = await openspecTick();
 *   if (tick.last_planning_change_at > lastSeen) rerender();
 */

import { invoke } from "@tauri-apps/api/core";

// =============================================================================
// Types (mirror the Rust `Commands::OpenspecTickPayload` + friends)
// =============================================================================

/** A change entry -- exactly what `openspec list --json` emits. */
export interface ChangeSummary {
  name: string;
  completed_tasks: number;
  total_tasks: number;
  /** ISO-8601 UTC; absent if the bin omitted it. */
  last_modified: string | null;
  status: string | null;
}

/**
 * One row of ~/.gameplan/planning-sessions/<owner>/<repo>/<issue>.jsonl.
 * Mirrors iter_sessions() in src/gameplan/planning_session.py exactly --
 * the iterator yields paths, the Rust side stirs in the ISO-8601 mtime
 * and ships the tuple back.
 */
export interface PlanningSummary {
  owner: string;
  repo: string;
  issue: number;
  /** ISO-8601 UTC; absent if the file could not be stat'd. */
  last_modified_iso8601: string | null;
}

/**
 * One row of REPO_ROOT/openspec/specs/* -- the on-disk long-term
 * capabilities. Drives the dashboard's "Long-term specs" section
 * and the `/openspec/spec/<capability>` route. The Rust side
 * walks `<repo>/openspec/specs/` directly (no subprocess) so a
 * broken or missing vendored CLI never blanks the list.
 */
export interface SpecSummary {
  capability: string;
  /** True when `delta.md` exists alongside `spec.md`. */
  has_delta: boolean;
  /** True when `tasks.md` exists alongside `spec.md`. */
  has_tasks: boolean;
  /** ISO-8601 UTC second-precision mtime of `spec.md`. */
  updated_at: string | null;
}

/** What the polling integration stores under useState<OpenspecTick|null>. */
export interface OpenspecTick {
  /** Server wall clock, ISO-8601 UTC second-precision. */
  now: string;
  changes: ChangeSummary[];
  /**
   * Long-lived spec count (just the count, not the bodies).
   * Drives the legacy "Specs" tab badge; the inline "Long-term
   * specs" section reads `specs` instead.
   */
  specs_count: number;
  /**
   * Long-term capability specs from the disk walk.
   * The dashboard's "Long-term specs" section renders one row per
   * entry; each row links to `/openspec/spec/<capability>`. Empty
   * when the specs dir doesn't exist yet.
   */
  specs: SpecSummary[];
  planning_sessions: PlanningSummary[];
  /** semver read from the vendored package.json; "unknown" if missing. */
  version_local: string;
  /** semver from npm; "unknown" on timeout / network failure. */
  version_remote: string;
  /** Max mtime across openspec changes, ISO-8601 UTC second-precision. */
  last_openspec_change_at: string | null;
  /** Max mtime across planning-sessions, ISO-8601 UTC second-precision. */
  last_planning_change_at: string | null;
}

// =============================================================================
// Wrapper
// =============================================================================

/**
 * Fetch a fresh dashboard snapshot. Designed to be called from a
 * 3-second setInterval -- soft-failure semantics on the Rust
 * side mean this resolves with empty arrays / "unknown" rather
 * than rejecting, so a transient IPC glitch does not blow up the
 * React tree.
 */
export async function openspecTick(): Promise<OpenspecTick> {
  return invoke<OpenspecTick>("openspec_tick");
}
