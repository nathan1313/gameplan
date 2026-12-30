/**
 * batchOrder — phase + priority conventions for batch execution.
 *
 * Label conventions (documented in the github-issues skill):
 *   phase:N          — execution wave. Unlabeled = 0 (unphased:
 *                      runs first, gates nothing after it).
 *   priority:high|medium|low — order within a phase.
 *
 * Batch runs sort by (phase, priority, screen order). A failed
 * phase halts LATER phases (phases exist for dependency
 * ordering — don't build on a failed foundation); failures within
 * a phase don't stop the rest of that phase.
 */

export interface LabeledIssue {
  labels: string[];
}

/** Parse the phase label. 0 = unphased. */
export function parsePhase(labels: string[]): number {
  for (const l of labels) {
    const m = /^phase:(\d+)$/.exec(l.trim());
    if (m) return parseInt(m[1], 10);
  }
  return 0;
}

/** Priority rank: high=0, medium=1, low=2, unlabeled=3. */
export function parsePriority(labels: string[]): number {
  for (const l of labels) {
    const v = l.trim().toLowerCase();
    if (v === "priority:high") return 0;
    if (v === "priority:medium") return 1;
    if (v === "priority:low") return 2;
  }
  return 3;
}

/**
 * Stable sort by (phase, priority) preserving screen order within
 * a bucket. Returns a new array.
 */
export function sortForBatch<T extends LabeledIssue>(issues: T[]): T[] {
  return issues
    .map((issue, index) => ({ issue, index }))
    .sort((a, b) => {
      const dPhase = parsePhase(a.issue.labels) - parsePhase(b.issue.labels);
      if (dPhase !== 0) return dPhase;
      const dPri =
        parsePriority(a.issue.labels) - parsePriority(b.issue.labels);
      if (dPri !== 0) return dPri;
      return a.index - b.index;
    })
    .map(({ issue }) => issue);
}
