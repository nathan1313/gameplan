/**
 * openspec — typed wrappers around the Tauri commands that drive the
 * vendored `@fission-ai/openspec` CLI. Every UI surface for the v3
 * openspec workflow goes through this module.
 *
 * The Rust side spawns the vendored bin (see `v2/src-tauri/src/openspec.rs`);
 * this module just shape-checks the responses. See spec at
 * `v2/openspec/changes/v3-embedded-openspec-lib/specs/tauri-openspec-bridge/spec.md`.
 */

import { invoke } from "@tauri-apps/api/core";

// =============================================================================
// Types (mirror ChangeStatus / ArtifactStatus / etc. from the openspec lib)
// =============================================================================

/** A single row from `openspec list --json`. */
export interface ChangeListEntry {
  name: string;
  completedTasks: number;
  totalTasks: number;
  lastModified: string; // ISO timestamp
  status: "no-tasks" | "complete" | "in-progress";
}

export interface ChangeListResponse {
  changes: ChangeListEntry[];
  root?: { path: string; source: string };
}

/** Long-lived capability spec. */
export interface SpecListEntry {
  id: string;
  requirementCount: number;
}

export interface SpecListResponse {
  specs: SpecListEntry[];
  root?: { path: string; source: string };
}

/** Per-artifact status inside a single change. */
export type ArtifactStatusKind = "done" | "ready" | "blocked" | "skipped";

export interface ArtifactStatus {
  id: string;
  status: ArtifactStatusKind;
  missingDeps?: string[];
  outputPath?: string;
}

export interface ArtifactPathSummary {
  outputPath: string;
  resolvedOutputPath: string;
  existingOutputPaths: string[];
}

export interface ChangeStatus {
  changeName: string;
  schemaName: string;
  artifactPaths: Record<string, ArtifactPathSummary>;
  nextSteps: string[];
  artifacts: ArtifactStatus[];
  applyRequires: string[];
  isPlanningComplete: boolean;
  isComplete: boolean;
}

// =============================================================================
// Wrappers
// =============================================================================

/**
 * Helper: invoke an openspec Tauri command with a normalized
 * payload where every undefined value becomes null. Tauri treats
 * undefined args as missing keys; the Rust serde deserializer
 * expects null for Option<T> fields. Keeps the per-command
 * wrappers below terse.
 */
async function invokeOpenspec<T>(
  command: string,
  payload: Record<string, unknown>,
): Promise<T> {
  const normalized: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(payload)) {
    normalized[k] = v === undefined ? null : v;
  }
  return invoke<T>(command, normalized);
}

export async function listChanges(root?: string): Promise<ChangeListResponse> {
  return invokeOpenspec<ChangeListResponse>("openspec_list_changes", { root });
}

export async function listSpecs(root?: string): Promise<SpecListResponse> {
  // Renamed `openspec_list_specs` -> `openspec_list_specs_structured`
  // when the disk-walking capability-spec commands (step 5 of the
  // planning-workflow gap) took the original name. The dashboard's
  // loadDashboard() still consumes this shape; the new long-term
  // specs tab has its own types in `openspecSpec.ts`.
  return invokeOpenspec<SpecListResponse>("openspec_list_specs_structured", {
    root,
  });
}

export async function getStatus(
  changeName: string,
  root?: string,
): Promise<ChangeStatus> {
  return invokeOpenspec<ChangeStatus>("openspec_status", { change: changeName, root });
}

export interface NewChangeOptions {
  name: string;
  description?: string;
  goal?: string;
  root?: string;
}

export async function newChange(opts: NewChangeOptions): Promise<unknown> {
  return invokeOpenspec<unknown>("openspec_new_change", {
    name: opts.name,
    description: opts.description,
    goal: opts.goal,
    root: opts.root,
  });
}

export async function readArtifact(
  changeName: string,
  artifactPath: string,
  root?: string,
): Promise<string> {
  return invokeOpenspec<string>("openspec_read_artifact", {
    change: changeName,
    artifactPath,
    root,
  });
}

export async function writeArtifact(
  changeName: string,
  artifactPath: string,
  contents: string,
  root?: string,
): Promise<void> {
  await invokeOpenspec<void>("openspec_write_artifact", {
    change: changeName,
    artifactPath,
    contents,
    root,
  });
}

export async function validate(
  changeName: string,
  root?: string,
): Promise<unknown> {
  return invokeOpenspec<unknown>("openspec_validate", { change: changeName, root });
}

export async function validateAll(root?: string): Promise<unknown> {
  return invokeOpenspec<unknown>("openspec_validate_all", { root });
}

export async function archive(
  changeName: string,
  root?: string,
): Promise<unknown> {
  return invokeOpenspec<unknown>("openspec_archive", { change: changeName, root });
}

export async function instructions(
  artifact: string,
  changeName: string,
  root?: string,
): Promise<unknown> {
  return invokeOpenspec<unknown>("openspec_instructions", {
    artifact,
    change: changeName,
    root,
  });
}

export async function currentVersion(): Promise<string> {
  return invoke<string>("openspec_current_version");
}

export async function latestVersion(): Promise<string> {
  return invoke<string>("openspec_latest_version");
}

/**
 * Bump the vendored @fission-ai/openspec to `version` (semver). Runs
 * `pnpm add @fission-ai/openspec@<version> --save-exact` in v2 and
 * returns the new current version. The operator must restart the
 * Tauri app for the new bin to take effect (in-memory cache).
 */
export async function updateTo(version: string): Promise<string> {
  return invokeOpenspec<string>("openspec_update_to", { version });
}

/**
 * Start a streaming update: pnpm output arrives as
 * "openspec-update://log" events, completion as
 * "openspec-update://done". Returns immediately.
 */
export async function updateStart(version: string): Promise<void> {
  await invokeOpenspec<void>("openspec_update_start", { version });
}
