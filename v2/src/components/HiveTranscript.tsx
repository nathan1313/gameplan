/**
 * HiveTranscript — renders a hive step's transcript as a dialogue
 * thread: manager decisions in one visual lane, worker outputs in
 * another, final synthesis pinned at the bottom. Used by RunDetail
 * when a step's raw_output carries the hive appendix.
 */

import { useMemo } from "react";

import { parseHiveTranscript } from "../lib/hiveTranscript";

export function HiveTranscript({ raw }: { raw: string }) {
  const parsed = useMemo(() => parseHiveTranscript(raw), [raw]);
  if (!parsed) return null;

  return (
    <div className="space-y-2" data-testid="hive-transcript">
      {parsed.sections.map((s, i) => (
        <div
          key={i}
          className={
            s.kind === "manager"
              ? "ml-6 rounded border border-sky-800 bg-sky-950/40 p-2"
              : "mr-6 rounded border border-border bg-background p-2"
          }
          data-testid={`hive-section-${s.kind}`}
        >
          <p className="mb-1 font-mono text-xs text-muted-foreground">{s.label}</p>
          <pre className="whitespace-pre-wrap font-mono text-xs text-foreground">
            {s.body}
          </pre>
        </div>
      ))}
      {parsed.finalOutput ? (
        <div
          className="rounded border border-green-800 bg-green-950/40 p-2"
          data-testid="hive-final"
        >
          <p className="mb-1 font-mono text-xs text-green-400">final synthesis</p>
          <pre className="whitespace-pre-wrap font-mono text-xs text-foreground">
            {parsed.finalOutput}
          </pre>
        </div>
      ) : null}
    </div>
  );
}
