/**
 * issuesLoader — TypeScript wrapper for the Tauri list_open_issues
 * and spawn_run commands.
 *
 * The Rust side (v2-tauri-list-open-issues, v2-tauri-spawn-run)
 * shipped alongside this commit. The loader calls invoke() first
 * and only falls back to a hardcoded stub list when invoke throws
 * (e.g. tests run in jsdom without a Tauri runtime).
 */


import { invoke } from "@tauri-apps/api/core";

export interface Issue {
  number: number;
  title: string;
  repo: string;
  labels: string[];
  /** Human-readable age like "3d", "12h", "2w". */
  age: string;
}

const STUB_ISSUES: Issue[] = [
  {
    number: 122,
    title: "Title field rejects commas",
    repo: "example/mobile-app",
    labels: ["bug", "ios"],
    age: "3d",
  },
  {
    number: 119,
    title: "Slider a11y label missing on grid",
    repo: "example/mobile-app",
    labels: ["a11y", "ios"],
    age: "12h",
  },
  {
    number: 42,
    title: "README typo in setup section",
    repo: "example/api-server",
    labels: ["docs"],
    age: "2w",
  },
];

/**
 * List open issues across the configured repos.
 */
export async function listOpenIssues(): Promise<Issue[]> {
  try {
    return await invoke<Issue[]>("list_open_issues");
  } catch {
    return STUB_ISSUES;
  }
}

/**
 * Spawn a gameplan run for a given issue + plan.
 * The Tauri Rust side will exec `gameplan run` as a detached subprocess.
 */
export async function spawnRun(
  repo: string,
  issueNumber: number,
  planName: string,
): Promise<string> {
  return await invoke<string>("spawn_run", {
    repo,
    issueNumber,
    planName,
  });
}

/**
 * Dry-run a gameplan for the given issue + plan and return the
 * `gameplan run --dry-run --json` output as a string. The Rust side
 * shells out, captures stdout, and returns it verbatim — the GUI
 * parses the JSON itself. Issue #138 mirrors the CLI dry-run
 * affordance on the Issues page.
 */
export async function dryRun(
  repo: string,
  issueNumber: number,
  planName: string,
): Promise<string> {
  return await invoke<string>("dry_run", {
    repo,
    issueNumber,
    planName,
  });
}
