/**
 * /issues — open-issue browser grouped by project (repo).
 *
 * Each project is a collapsible group with a select-all checkbox
 * in its header (indeterminate when partially selected). Rows
 * carry their own checkbox; selection state lives here so a batch
 * action can consume it. Each row links to the guided openspec
 * planning session (plan-first replaced the old direct Run).
 */

import { useCallback, useEffect, useMemo, useState } from "react";

import { listOpenIssues, type Issue } from "../lib/issuesLoader";
import { IssueRow } from "../components/IssueRow";
import { BatchPanel } from "../components/BatchPanel";
import {
  batchPlanStart,
  batchRunStart,
  issuePlanned,
} from "../lib/batchLoader";
import { listPlans } from "../lib/planLoader";
import { parsePhase, sortForBatch } from "../lib/batchOrder";

function issueKey(issue: Issue): string {
  return `${issue.repo}#${issue.number}`;
}

export default function Issues() {
  const [issues, setIssues] = useState<Issue[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [plans, setPlans] = useState<string[]>([]);
  const [runPlan, setRunPlan] = useState("");
  const [plannedMap, setPlannedMap] = useState<Record<string, boolean>>({});
  const [batchError, setBatchError] = useState<string | null>(null);

  // Plan list for the batch-run picker.
  useEffect(() => {
    let cancelled = false;
    listPlans()
      .then((names) => {
        if (cancelled) return;
        setPlans(names);
        if (names.length > 0) setRunPlan((p) => p || names[0]);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  const selectedIssues = useMemo(
    () => issues.filter((i) => selected.has(issueKey(i))),
    [issues, selected],
  );

  // Probe planned-status for the current selection (search-only on
  // the Rust side — never clones). Re-run after a batch plan
  // completes so the Run button enables.
  const probePlanned = useCallback(() => {
    for (const issue of selectedIssues) {
      issuePlanned(issue.repo, issue.number)
        .then((planned) => {
          setPlannedMap((prev) => ({ ...prev, [issueKey(issue)]: planned }));
        })
        .catch(() => {});
    }
  }, [selectedIssues]);
  useEffect(() => {
    probePlanned();
  }, [probePlanned]);

  const allSelectedPlanned =
    selectedIssues.length > 0 &&
    selectedIssues.every((i) => plannedMap[issueKey(i)]);

  function handleBatchPlan() {
    setBatchError(null);
    batchPlanStart(
      selectedIssues.map((i) => ({ repo: i.repo, number: i.number })),
    ).catch((e) => setBatchError(e instanceof Error ? e.message : String(e)));
  }

  function handleBatchRun() {
    setBatchError(null);
    // phase:N then priority:high|medium|low, screen order within a
    // bucket. The Rust side re-sorts by phase (stable) and halts
    // later phases on a phase failure.
    const ordered = sortForBatch(selectedIssues).map((i) => ({
      repo: i.repo,
      number: i.number,
      phase: parsePhase(i.labels),
    }));
    batchRunStart(ordered, runPlan).catch((e) =>
      setBatchError(e instanceof Error ? e.message : String(e)),
    );
  }

  useEffect(() => {
    let cancelled = false;
    listOpenIssues()
      .then((result) => {
        if (cancelled) return;
        setIssues(result);
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        setError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Group by repo, sorted alphabetically. Issue order within a
  // group is preserved from the loader.
  const groups = useMemo(() => {
    const map = new Map<string, Issue[]>();
    for (const issue of issues) {
      const list = map.get(issue.repo) ?? [];
      list.push(issue);
      map.set(issue.repo, list);
    }
    return [...map.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  }, [issues]);

  function toggleCollapsed(repo: string) {
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(repo)) next.delete(repo);
      else next.add(repo);
      return next;
    });
  }

  function toggleOne(key: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  function toggleGroupSelection(repo: string, groupIssues: Issue[]) {
    setSelected((prev) => {
      const next = new Set(prev);
      const keys = groupIssues.map(issueKey);
      const allSelected = keys.every((k) => next.has(k));
      if (allSelected) {
        for (const k of keys) next.delete(k);
      } else {
        for (const k of keys) next.add(k);
      }
      return next;
    });
  }

  return (
    <div className="space-y-4">
      <div className="flex items-baseline gap-4">
        <h2 className="text-2xl font-bold">Issues</h2>
        {selected.size > 0 ? (
          <span className="text-sm text-sky-300" data-testid="issues-selected-count">
            {selected.size} selected
          </span>
        ) : null}
        {selected.size > 0 ? (
          <span className="flex items-center gap-2" data-testid="batch-bar">
            <button
              type="button"
              className="rounded bg-blue-600 px-3 py-1 text-xs font-semibold text-white hover:bg-blue-700"
              data-testid="batch-plan-button"
              onClick={handleBatchPlan}
            >
              Plan selected
            </button>
            <select
              className="rounded border border-border bg-card px-2 py-1 text-xs text-foreground"
              data-testid="batch-run-plan"
              value={runPlan}
              onChange={(e) => setRunPlan(e.target.value)}
            >
              {plans.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="rounded bg-green-700 px-3 py-1 text-xs font-semibold text-white hover:bg-green-600 disabled:cursor-not-allowed disabled:opacity-50"
              data-testid="batch-run-button"
              disabled={!allSelectedPlanned}
              title={
                allSelectedPlanned
                  ? "spawn a run per selected issue"
                  : "enabled when every selected issue has a planned openspec change"
              }
              onClick={handleBatchRun}
            >
              Run selected
            </button>
          </span>
        ) : null}
        {batchError ? (
          <span className="text-sm text-red-400" data-testid="batch-error">
            {batchError}
          </span>
        ) : null}
      </div>
      <BatchPanel onPlanDone={probePlanned} />
      {error ? (
        <p className="text-red-400" data-testid="issues-error">
          error: {error}
        </p>
      ) : null}
      {loading ? (
        <p className="text-muted-foreground" data-testid="issues-loading">loading...</p>
      ) : issues.length === 0 ? (
        <p className="text-muted-foreground" data-testid="issues-empty">
          (no open issues)
        </p>
      ) : (
        <table className="w-full text-sm" data-testid="issues-table">
          <thead className="border-b border-border text-left">
            <tr>
              <th className="px-3 py-2 w-8" />
              <th className="px-3 py-2">#</th>
              <th className="px-3 py-2">title</th>
              <th className="px-3 py-2">labels</th>
              <th className="px-3 py-2">age</th>
              <th className="px-3 py-2">run</th>
            </tr>
          </thead>
          <tbody>
            {groups.map(([repo, groupIssues]) => {
              const keys = groupIssues.map(issueKey);
              const selectedCount = keys.filter((k) => selected.has(k)).length;
              const allSelected = selectedCount === keys.length;
              const partiallySelected = selectedCount > 0 && !allSelected;
              const isCollapsed = collapsed.has(repo);
              return (
                <GroupedRows
                  key={repo}
                  repo={repo}
                  issues={groupIssues}
                  isCollapsed={isCollapsed}
                  allSelected={allSelected}
                  partiallySelected={partiallySelected}
                  selected={selected}
                  onToggleCollapsed={() => toggleCollapsed(repo)}
                  onToggleAll={() => toggleGroupSelection(repo, groupIssues)}
                  onToggleOne={toggleOne}
                />
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}

interface GroupedRowsProps {
  repo: string;
  issues: Issue[];
  isCollapsed: boolean;
  allSelected: boolean;
  partiallySelected: boolean;
  selected: Set<string>;
  onToggleCollapsed: () => void;
  onToggleAll: () => void;
  onToggleOne: (key: string) => void;
}

function GroupedRows({
  repo,
  issues,
  isCollapsed,
  allSelected,
  partiallySelected,
  selected,
  onToggleCollapsed,
  onToggleAll,
  onToggleOne,
}: GroupedRowsProps) {
  return (
    <>
      <tr className="bg-card" data-testid="issue-group-header" data-repo={repo}>
        <td colSpan={6} className="px-3 py-2">
          <span className="flex items-center gap-2">
            <button
              type="button"
              className="w-5 text-muted-foreground hover:text-foreground"
              data-testid="group-collapse-toggle"
              aria-label={isCollapsed ? `expand ${repo}` : `collapse ${repo}`}
              onClick={onToggleCollapsed}
            >
              {isCollapsed ? "▸" : "▾"}
            </button>
            <input
              type="checkbox"
              data-testid="group-select-all"
              checked={allSelected}
              // indeterminate is a DOM-only property, not a JSX attr.
              ref={(el) => {
                if (el) el.indeterminate = partiallySelected;
              }}
              onChange={onToggleAll}
            />
            <span className="font-semibold">{repo}</span>
            <span className="text-xs text-muted-foreground">({issues.length})</span>
          </span>
        </td>
      </tr>
      {isCollapsed
        ? null
        : issues.map((issue) => (
            <IssueRow
              key={issueKey(issue)}
              issue={issue}
              selected={selected.has(issueKey(issue))}
              onToggle={() => onToggleOne(issueKey(issue))}
            />
          ))}
    </>
  );
}
