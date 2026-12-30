/**
 * planningChat — one turn of the per-issue openspec planning chat,
 * plus the parser for the model's tagged artifact blocks.
 *
 * The planning system prompt (Rust side, commands.rs) instructs the
 * model to emit agreed artifacts as fenced blocks tagged with their
 * change-relative path:
 *
 *   ```openspec:proposal.md
 *   <full file contents>
 *   ```
 *
 * The UI renders a "Write to change" button under each block.
 */

import { invoke } from "@tauri-apps/api/core";

export interface PlanningChatTurn {
  answer: string;
  session_id: string;
}

export async function planningChat(opts: {
  provider: string;
  modelId: string;
  message: string;
  sessionId?: string;
  /** Issue's repo checkout — scopes the model's tools to that repo. */
  cwd?: string;
}): Promise<PlanningChatTurn> {
  return invoke<PlanningChatTurn>("planning_chat", {
    provider: opts.provider,
    modelId: opts.modelId,
    message: opts.message,
    sessionId: opts.sessionId ?? null,
    cwd: opts.cwd ?? null,
  });
}

/**
 * Resolve an owner/repo to a local checkout, cloning into
 * ~/projects/<repo> if needed. The planner scopes the chat and
 * the openspec artifact writes to this root.
 */
export async function ensureRepoCheckout(repo: string): Promise<string> {
  return invoke<string>("ensure_repo_checkout", { repo });
}

export interface ArtifactBlock {
  /** Change-relative path, e.g. "proposal.md" or "specs/foo/spec.md". */
  path: string;
  contents: string;
}

/**
 * Extract every ```openspec:<path> fenced block from a chat answer.
 * Path is validated loosely here (no traversal); the Rust
 * write_artifact command re-validates.
 */
export function extractArtifactBlocks(text: string): ArtifactBlock[] {
  const out: ArtifactBlock[] = [];
  const re = /```openspec:([^\s`]+)\s*\n([\s\S]*?)```/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    const path = m[1].trim();
    if (path === "" || path.includes("..") || path.startsWith("/")) continue;
    out.push({ path, contents: m[2].trim() });
  }
  return out;
}
