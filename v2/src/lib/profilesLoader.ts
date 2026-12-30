/**
 * profilesLoader — Tauri wrappers for the profile surface plus the
 * model catalog and issue fetcher used by the live preview.
 *
 * The Rust bridge (#53) reads/writes ~/.gameplan/profiles/*.yaml
 * and flat-maps the nested model: block. The hermes catalog is
 * pulled from ~/.hermes/models_dev_cache.json (a single file hermes
 * itself maintains).
 */

import { invoke } from "@tauri-apps/api/core";

export interface HiveWorker {
  profile: string;
  role: string;
  /**
   * Stable per-row identity used as the React `key` so that removing
   * a worker preserves focus/value/selection on the survivors. Not
   * persisted to YAML — computed client-side from `profile+role` on
   * load and stamped with a unique value on `addWorker()` so empty
   * new rows are still distinguishable.
   */
  id?: string;
}

export interface HiveConfig {
  manager: string;
  workers: HiveWorker[];
  /** Manager delegation-loop cap; default 6. */
  max_rounds?: number;
}

export interface Profile {
  name: string;
  /** Optional human-readable name shown in the picker; falls back to `name`. */
  display_name?: string;
  model_provider: string;
  model_id: string;
  base_url?: string;
  system_prompt: string;
  prompt_template: string;
  /** Optional enforcement cap; null/undefined = no budget (subscription models). */
  budget_usd?: number | null;
  /**
   * Present iff this profile is a hive: workers run the step prompt
   * in parallel, the manager synthesizes. Model fields are unused
   * in hive mode (the manager member supplies the synthesis model).
   */
  hive?: HiveConfig | null;
}

export interface CatalogModel {
  id: string;
  name: string;
}

export interface CatalogProvider {
  id: string;
  name: string;
  api?: string;
  env: string[];
  models: CatalogModel[];
}

export interface GhIssue {
  number: number;
  title: string;
  body: string;
}

const STUB_PROFILES: Profile[] = [
  {
    name: "example-coder",
    model_provider: "minimax-oauth",
    model_id: "MiniMax-M3",
    system_prompt: "You are a senior software engineer working on the target repository.",
    prompt_template: "ISSUE: {{state.issue_number}}\nBODY:\n{{state.issue.body}}",
    budget_usd: 0.5,
  },
  {
    name: "example-validator",
    model_provider: "openrouter",
    model_id: "deepseek/deepseek-v4-flash-0731",
    system_prompt: "You are a senior software engineer reviewing a proposed fix.",
    prompt_template: "Review the diff on branch `{{state.branch}}` against the issue below.",
    budget_usd: 0.02,
  },
];

export async function listProfiles(): Promise<Profile[]> {
  try {
    return await invoke<Profile[]>("list_profiles");
  } catch {
    return STUB_PROFILES;
  }
}

export async function listProfileNames(): Promise<string[]> {
  return (await listProfiles()).map((p) => p.name);
}

export async function getProfile(name: string): Promise<Profile | null> {
  const all = await listProfiles();
  return all.find((p) => p.name === name) ?? null;
}

export async function saveProfile(name: string, profile: Profile): Promise<void> {
  await invoke<void>("write_profile", { name, profile });
}

export async function copyProfile(src: string, dst: string): Promise<void> {
  await invoke<void>("copy_profile", { src, dst });
}

export async function deleteProfile(name: string): Promise<void> {
  await invoke<void>("delete_profile", { name });
}

export async function listHermesModels(): Promise<CatalogProvider[]> {
  return invoke<CatalogProvider[]>("list_hemes_models");
}

// ----- Profile generator chat -----

export interface ProfileChatTurn {
  answer: string;
  session_id: string;
}

/**
 * One turn of the profile-generator chat. The Rust side runs
 * `hermes chat -Q --oneshot --query-file <f>` with the generator
 * system prompt on the first turn and `--resume <session_id>` on
 * later turns, so the model keeps conversation context.
 */
export async function profileChat(opts: {
  provider: string;
  modelId: string;
  message: string;
  sessionId?: string;
}): Promise<ProfileChatTurn> {
  return invoke<ProfileChatTurn>("profile_chat", {
    provider: opts.provider,
    modelId: opts.modelId,
    message: opts.message,
    sessionId: opts.sessionId ?? null,
  });
}

/**
 * Create a profile from a raw YAML document (the chat's final
 * ```yaml block). Returns the created profile's name; errors on
 * overwrite / missing fields / traversal.
 */
export async function createProfileFromYaml(contents: string): Promise<string> {
  return invoke<string>("create_profile_from_yaml", { contents });
}

export async function fetchIssueGh(
  repo: string,
  number: number,
): Promise<GhIssue> {
  return invoke<GhIssue>("fetch_issue_gh", { repo, number });
}
