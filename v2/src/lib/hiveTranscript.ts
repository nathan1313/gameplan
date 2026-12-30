/**
 * hiveTranscript — parse the "--- hive transcript ---" appendix
 * that _run_hive appends to a hive step's raw_output into labeled
 * sections, so RunDetail can render the manager/worker dialogue
 * as a thread instead of a wall of text.
 *
 * Appendix format (src/gameplan/hermes.py):
 *
 *   --- hive transcript ---
 *   ## Round 1 — implementer (worker-a)
 *
 *   <output>
 *
 *   ## Manager (round 1 decision)
 *
 *   <output>
 */

export interface HiveTranscriptSection {
  /** e.g. "Round 1 — implementer (worker-a)" or "Manager (round 1 decision)" */
  label: string;
  body: string;
  kind: "worker" | "manager";
}

export interface ParsedHiveTranscript {
  /** Everything before the appendix marker (the FINAL turn's raw output). */
  finalOutput: string;
  sections: HiveTranscriptSection[];
}

const MARKER = "--- hive transcript ---";
const SECTION_RE = /^## (Round \d+ — .+|Manager \(round \d+ decision\))\s*$/gm;

/** Returns null when raw_output carries no hive transcript. */
export function parseHiveTranscript(raw: string): ParsedHiveTranscript | null {
  const idx = raw.indexOf(MARKER);
  if (idx === -1) return null;
  const finalOutput = raw.slice(0, idx).trim();
  const appendix = raw.slice(idx + MARKER.length);

  const matches = [...appendix.matchAll(SECTION_RE)];
  const sections: HiveTranscriptSection[] = matches.map((m, i) => {
    const label = m[1];
    const start = m.index + m[0].length;
    const end = i + 1 < matches.length ? matches[i + 1].index : appendix.length;
    return {
      label,
      body: appendix.slice(start, end).trim(),
      kind: label.startsWith("Manager") ? "manager" : "worker",
    };
  });
  return { finalOutput, sections };
}
