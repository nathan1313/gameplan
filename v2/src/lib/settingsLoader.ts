/**
 * settingsLoader — GUI settings (~/.gameplan/gui-settings.yaml)
 * and secrets-status helpers (mirror src/gameplan/load_secrets.py).
 */

import { invoke } from "@tauri-apps/api/core";

export interface GuiSettings {
  projects_root?: string | null;
  default_model_provider?: string | null;
  default_model_id?: string | null;
  /** #140: dark | light | system. */
  theme?: string | null;
}

export type Theme = "dark" | "light" | "system";

export async function getGuiSettings(): Promise<GuiSettings> {
  return invoke<GuiSettings>("get_gui_settings");
}

export async function setProjectsRoot(path: string): Promise<GuiSettings> {
  return invoke<GuiSettings>("set_projects_root", { path });
}

/**
 * Persist the default model pre-fill used by the GUI run form.
 * Pass empty strings to clear either field. Issue #123.
 */
export async function setDefaultModel(
  provider: string,
  modelId: string,
): Promise<GuiSettings> {
  return invoke<GuiSettings>("set_default_model", { provider, modelId });
}

/**
 * #140: persist the GUI theme. Caller must already have applied the
 * class change on `<html>` (this just writes the setting).
 */
export async function setTheme(theme: Theme): Promise<GuiSettings> {
  return invoke<GuiSettings>("set_theme", { theme });
}

/**
 * Mirrors the v1 load_secrets.ENV_CHAIN.
 * - `wired` = any of the chain entries is reachable from the GUI process.
 * - `gamehome_symlink_target` = `~/.gameplan/.env.secrets` specifically,
 *   which is the path the cwd-independent env-chain check relies on.
 *
 * The GUI calls this on launch; if `wired` is false, every run spawned
 * from the GUI will fail at secret load.
 */
export interface SecretsStatus {
  wired: boolean;
  candidates: string[];
  found_at: string | null;
  gamehome_symlink_target: boolean;
}

export async function checkSecrets(): Promise<SecretsStatus> {
  return invoke<SecretsStatus>("check_secrets");
}

/**
 * Creates ~/.gameplan/.env.secrets as a symlink to `source`.
 * Source must be an absolute path to an existing file.
 */
export async function wireSecrets(source: string): Promise<SecretsStatus> {
  return invoke<SecretsStatus>("wire_secrets", { source });
}