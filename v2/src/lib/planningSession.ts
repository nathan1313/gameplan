/**
 * planningSession — typed wrappers around the Rust commands that
 * append/load planning-chat sessions.
 *
 * The Rust side owns `~/.gameplan/planning-sessions/<owner>/<repo>/<issue>.jsonl`
 * so the on-disk convention matches the Python CLI's `gameplan openspec
 * chat` REPL exactly. See `src/gameplan/planning_session.py` for the
 * format.
 *
 * These wrappers never cache: the React store IS the in-memory cache;
 * every mount rehydrates from disk so a refresh, a tab close, or a switch
 * to the CLI mid-conversation doesn't lose state.
 */

import { invoke } from "@tauri-apps/api/core";

export interface PlanningTurn {
  role: "user" | "assistant" | "system";
  text: string;
  ts: string;
  model: string | null;
  changeName: string | null;
}

const asTurn = (raw: {
  role: string;
  text: string;
  ts: string;
  model: string | null;
  change_name: string | null;
}): PlanningTurn => ({
  role: raw.role as PlanningTurn["role"],
  text: raw.text,
  ts: raw.ts,
  model: raw.model,
  changeName: raw.change_name,
});

/** Append one user/assistant/system turn to the session log. */
export async function appendTurn(
  repo: string,
  issue: number,
  role: "user" | "assistant" | "system",
  text: string,
  opts: { model?: string | null; changeName?: string | null } = {},
): Promise<PlanningTurn> {
  const raw = await invoke<{
    role: string;
    text: string;
    ts: string;
    model: string | null;
    change_name: string | null;
  }>("planning_session_append", {
    repo,
    issue,
    role,
    text,
    model: opts.model ?? null,
    changeName: opts.changeName ?? null,
  });
  return asTurn(raw);
}

/** Load the full session (oldest first). Returns [] if no log yet. */
export async function loadSession(
  repo: string,
  issue: number,
): Promise<PlanningTurn[]> {
  const rows = await invoke<
    Array<{
      role: string;
      text: string;
      ts: string;
      model: string | null;
      change_name: string | null;
    }>
  >("planning_session_load", { repo, issue });
  return rows.map(asTurn);
}

/** Quick existence check — cheap; uses stat, not full read. */
export async function sessionExists(
  repo: string,
  issue: number,
): Promise<boolean> {
  return invoke<boolean>("planning_session_exists", { repo, issue });
}
