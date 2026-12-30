/**
 * /runs/:runId — per-run detail view.
 *
 * Renders the run's step attempts from the step_results table
 * (v1 #50). Each attempt shows step_id, attempt number, outcome,
 * and summary; raw_output (the verbatim hermes answer) is
 * expandable per attempt — it is the primary debugging artifact
 * when a run fails.
 *
 * Data comes from listStepResults (Tauri list_step_results).
 */

import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ask } from "@tauri-apps/plugin-dialog";

import { listStepResults } from "../lib/stepResultsLoader";
import { cancelRun, listRuns } from "../lib/runsLoader";
import { spawnRun } from "../lib/issuesLoader";
import { StatusPill } from "../components/StatusPill";
import { HiveTranscript } from "../components/HiveTranscript";
import { parseHiveTranscript } from "../lib/hiveTranscript";
import type { Run, StepAttempt } from "../lib/types";

function AttemptRow({ attempt }: { attempt: StepAttempt }) {
  const [expanded, setExpanded] = useState(false);
  const isHive =
    attempt.raw_output != null && parseHiveTranscript(attempt.raw_output) !== null;
  return (
    <li
      className="rounded border border-border p-3"
      data-testid="attempt-row"
    >
      <div className="flex items-center gap-3 text-sm">
        <span className="font-mono font-semibold">{attempt.step_id}</span>
        <span className="text-muted-foreground">attempt {attempt.attempt}</span>
        <span
          className="rounded bg-secondary px-2 py-0.5 text-xs"
          data-testid="attempt-outcome"
        >
          {attempt.outcome ?? "?"}
        </span>
        {attempt.branch ? (
          <span className="font-mono text-xs text-muted-foreground">
            {attempt.branch}
          </span>
        ) : null}
        {isHive ? (
          <span
            className="rounded bg-purple-800 px-2 py-0.5 text-xs text-purple-100"
            data-testid="hive-badge"
          >
            hive
          </span>
        ) : null}
        {attempt.raw_output ? (
          <button
            type="button"
            className="ml-auto text-xs text-sky-400 hover:underline"
            onClick={() => setExpanded((v) => !v)}
            data-testid="toggle-raw"
          >
            {expanded ? "hide raw output" : "show raw output"}
          </button>
        ) : null}
      </div>
      {attempt.summary ? (
        <p className="mt-2 whitespace-pre-wrap text-sm text-foreground">
          {attempt.summary}
        </p>
      ) : null}
      {expanded && attempt.raw_output ? (
        isHive ? (
          <div className="mt-2 max-h-[32rem] overflow-auto rounded bg-background p-2">
            <HiveTranscript raw={attempt.raw_output} />
          </div>
        ) : (
          <pre
            className="mt-2 max-h-96 overflow-auto rounded bg-background p-2 text-xs"
            data-testid="raw-output"
          >
            {attempt.raw_output}
          </pre>
        )
      ) : null}
    </li>
  );
}

export default function RunDetail() {
  const { runId } = useParams<{ runId: string }>();
  const navigate = useNavigate();
  const [attempts, setAttempts] = useState<StepAttempt[]>([]);
  const [run, setRun] = useState<Run | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [cancelError, setCancelError] = useState<string | null>(null);

  // H5 (#169): persist the last non-null run record across polls so the
  // status pill doesn't vanish when the run ages out of listRuns(50).
  // A new fetch only overwrites the ref if it actually returns the run;
  // otherwise we keep showing the previous status. Reset on runId change
  // so navigating to a different run doesn't bleed a stale status.
  const lastRunRef = useRef<Run | null>(null);
  const lastRunIdRef = useRef<string | undefined>(undefined);
  if (lastRunIdRef.current !== runId) {
    lastRunIdRef.current = runId;
    lastRunRef.current = null;
  }

  useEffect(() => {
    let cancelled = false;
    if (!runId) return;
    // Fetch attempts and the run record in parallel. The run record
    // comes from listRuns (no dedicated get_run command); missing
    // from the recent-50 window keeps the prior status pill via the
    // ref instead of dropping to null.
    listStepResults(runId)
      .then((rows) => {
        if (!cancelled) setAttempts(rows);
      })
      .catch((e) => {
        if (!cancelled)
          setError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    listRuns(50)
      .then((runs) => {
        if (cancelled) return;
        const found = runs.find((r) => r.run_id === runId) ?? null;
        if (found) {
          lastRunRef.current = found;
          setRun(found);
        }
        // else: keep prior ref + state untouched
      })
      .catch(() => {
        /* status pill is best-effort */
      });
    return () => {
      cancelled = true;
    };
  }, [runId]);

  // Live watch: while the run is active, poll attempts + status
  // every 3s so a running hive's steps (and the transcript behind
  // them) stream in without a manual refresh. Stops on any
  // terminal status.
  const runActive =
    run?.status === "running" || run?.status === "cancel_requested";
  useEffect(() => {
    if (!runId || !runActive) return;
    const timer = setInterval(() => {
      listStepResults(runId)
        .then((rows) => setAttempts(rows))
        .catch(() => {});
      listRuns(50)
        .then((runs) => {
          const found = runs.find((r) => r.run_id === runId);
          if (found) {
            lastRunRef.current = found;
            setRun(found);
          }
          // H5: if the run aged out of the recent-50 window this poll,
          // keep the last-known status pill rather than clearing it.
        })
        .catch(() => {});
    }, 3000);
    return () => clearInterval(timer);
  }, [runId, runActive]);

  // #152: log-aggregator state — a free-text filter that hides any
  // attempt whose step_id, summary, branch, or raw_output doesn't
  // contain the query. Live-updates as the operator types.
  const [filter, setFilter] = useState("");
  const filteredAttempts = filter.trim()
    ? attempts.filter((a) => {
        const q = filter.toLowerCase();
        return (
          (a.step_id ?? "").toLowerCase().includes(q) ||
          (a.summary ?? "").toLowerCase().includes(q) ||
          (a.branch ?? "").toLowerCase().includes(q) ||
          (a.raw_output ?? "").toLowerCase().includes(q) ||
          (a.outcome ?? "").toLowerCase().includes(q)
        );
      })
    : attempts;

  // #152: per-step rollup — group attempts by step_id and surface
  // attempt count, latest outcome, and total cost. This is the
  // "log aggregator" surface that makes a run with 30 attempts of
  // 5 steps scannable instead of a flat dump.
  //
  // H6 (#169): track maxAttemptSeen separately from attemptCount.
  // Previously the code did `if (a.attempt >= prior.attemptCount)` AFTER
  // incrementing attemptCount, so the running count conflated with the
  // "latest attempt index we've seen". Out-of-order attempts were
  // misclassified and the wrong outcome/summary was surfaced as latest.
  const rollup = new Map<
    string,
    {
      stepId: string;
      attemptCount: number;
      maxAttemptSeen: number;
      latestOutcome: string | null;
      totalCostUsd: number;
      latestSummary: string;
    }
  >();
  for (const a of attempts) {
    const prior = rollup.get(a.step_id);
    const cost = Number(a.cost_usd ?? 0) || 0;
    if (!prior) {
      rollup.set(a.step_id, {
        stepId: a.step_id,
        attemptCount: 1,
        maxAttemptSeen: a.attempt,
        latestOutcome: a.outcome,
        totalCostUsd: cost,
        latestSummary: a.summary ?? "",
      });
    } else {
      prior.attemptCount += 1;
      prior.totalCostUsd += cost;
      // "Latest" is whichever attempt has the highest index we've
      // seen so far — independent of insertion order.
      if (a.attempt >= prior.maxAttemptSeen) {
        prior.maxAttemptSeen = a.attempt;
        prior.latestOutcome = a.outcome;
        prior.latestSummary = a.summary ?? "";
      }
    }
  }

  async function handleCancel() {
    if (!runId || !run || run.status !== "running" || cancelling) return;
    // Tauri's WKWebView silently swallows `window.confirm` dialogs,
    // so route destructive confirmations through the Tauri dialog plugin.
    const confirmed = await ask(
      `Cancel run ${runId.slice(0, 8)}? The runner exits at the next step boundary.`,
      { title: "Cancel run", kind: "warning", okLabel: "Cancel run", cancelLabel: "Keep running" },
    );
    if (!confirmed) return;
    setCancelling(true);
    setCancelError(null);
    try {
      const flagged = await cancelRun(runId);
      if (flagged) {
        setRun({ ...run, status: "cancel_requested" });
      } else {
        setCancelError("run already finished");
      }
    } catch (e) {
      setCancelError(e instanceof Error ? e.message : String(e));
    } finally {
      setCancelling(false);
    }
  }

  // Re-run: same plan + same ticket, fresh run. Only meaningful on
  // terminal states and when the run recorded which plan it used.
  const [rerunning, setRerunning] = useState(false);
  const [rerunError, setRerunError] = useState<string | null>(null);
  const canRerun =
    run != null &&
    run.plan_name != null &&
    run.status !== "running" &&
    run.status !== "cancel_requested";

  async function handleRerun() {
    if (!run?.plan_name || rerunning) return;
    setRerunning(true);
    setRerunError(null);
    try {
      const newRunId = await spawnRun(run.project, run.ticket_id, run.plan_name);
      navigate(`/runs/${encodeURIComponent(newRunId)}`);
    } catch (e) {
      setRerunError(e instanceof Error ? e.message : String(e));
      setRerunning(false);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-4">
        <Link
          to="/runs"
          className="text-sm text-sky-400 hover:underline"
          data-testid="back-to-runs"
        >
          ← runs
        </Link>
        <h2 className="font-mono text-xl font-bold" data-testid="run-id">
          {runId}
        </h2>
        {run ? <StatusPill status={run.status} /> : null}
        {run?.status === "running" ? (
          <button
            type="button"
            className="rounded border border-red-700 bg-red-900/30 px-3 py-1 text-sm text-red-300 hover:bg-red-900/60 disabled:cursor-not-allowed disabled:opacity-50"
            disabled={cancelling}
            onClick={handleCancel}
            data-testid="detail-cancel-run"
          >
            {cancelling ? "..." : "Cancel run"}
          </button>
        ) : null}
        {run?.status === "cancel_requested" ? (
          <span className="text-sm text-orange-400" data-testid="detail-cancel-pending">
            cancelling at next step boundary...
          </span>
        ) : null}
        {canRerun ? (
          <button
            type="button"
            className="rounded border border-green-700 bg-green-900/30 px-3 py-1 text-sm text-green-300 hover:bg-green-900/60 disabled:opacity-50"
            disabled={rerunning}
            onClick={handleRerun}
            data-testid="detail-rerun"
          >
            {rerunning ? "starting…" : "Re-run"}
          </button>
        ) : null}
      </div>
      {rerunError ? (
        <p className="text-sm text-red-400" data-testid="detail-rerun-error">
          {rerunError}
        </p>
      ) : null}
      {cancelError ? (
        <p className="text-sm text-red-400" data-testid="detail-cancel-error">
          {cancelError}
        </p>
      ) : null}
      {loading ? (
        <p className="text-muted-foreground">loading...</p>
      ) : error ? (
        <p className="text-red-400" data-testid="detail-error">
          error: {error}
        </p>
      ) : attempts.length === 0 ? (
        <p className="text-muted-foreground" data-testid="detail-empty">
          No step attempts recorded for this run (it may predate
          step_results persistence).
        </p>
      ) : (
        <>
          {/* #152: log aggregator — a one-line summary per step
              plus a free-text filter. Lives ABOVE the per-attempt
              transcript so the operator can scan outcomes first. */}
          {rollup.size > 0 ? (
            <div
              className="rounded border border-border bg-card p-3"
              data-testid="run-rollup"
            >
              <h3 className="mb-2 text-sm font-semibold uppercase tracking-wide text-muted-foreground">
                Step rollup
              </h3>
              <ul className="space-y-1 text-sm">
                {[...rollup.values()].map((r) => (
                  <li
                    key={r.stepId}
                    className="flex items-center gap-3"
                    data-testid="rollup-row"
                    data-step-id={r.stepId}
                  >
                    <span className="font-mono">{r.stepId}</span>
                    <span className="text-muted-foreground">
                      {r.attemptCount}× attempt{r.attemptCount === 1 ? "" : "s"}
                    </span>
                    <span
                      className={
                        r.latestOutcome === "ok"
                          ? "text-green-400"
                          : r.latestOutcome === "failure"
                            ? "text-red-400"
                            : r.latestOutcome === "needs_human"
                              ? "text-yellow-400"
                              : "text-muted-foreground"
                      }
                      data-testid="rollup-outcome"
                    >
                      {r.latestOutcome}
                    </span>
                    <span
                      className="ml-auto text-muted-foreground"
                      data-testid="rollup-cost"
                    >
                      ${r.totalCostUsd.toFixed(4)}
                    </span>
                  </li>
                ))}
              </ul>
              <div className="mt-3 flex items-center gap-2">
                <label
                  htmlFor="attempt-filter"
                  className="text-xs text-muted-foreground"
                >
                  filter:
                </label>
                <input
                  id="attempt-filter"
                  type="text"
                  value={filter}
                  onChange={(e) => setFilter(e.target.value)}
                  placeholder="step_id, summary, branch, raw_output…"
                  className="flex-1 rounded border border-border bg-background px-2 py-1 text-sm text-foreground"
                  data-testid="attempt-filter"
                />
                {filter.trim() ? (
                  <button
                    type="button"
                    onClick={() => setFilter("")}
                    className="rounded border border-border bg-secondary px-2 py-1 text-xs text-muted-foreground hover:bg-secondary"
                    data-testid="attempt-filter-clear"
                  >
                    clear
                  </button>
                ) : null}
                <span
                  className="text-xs text-muted-foreground"
                  data-testid="attempt-count"
                >
                  {filteredAttempts.length}/{attempts.length}
                </span>
              </div>
            </div>
          ) : null}
          <ul className="space-y-2" data-testid="attempt-list">
            {filteredAttempts.length === 0 && filter.trim() ? (
              <li
                className="text-muted-foreground"
                data-testid="attempt-filter-empty"
              >
                no attempts match &ldquo;{filter}&rdquo;
              </li>
            ) : (
              filteredAttempts.map((a) => (
                <AttemptRow
                  key={`${a.step_id}-${a.attempt}`}
                  attempt={a}
                />
              ))
            )}
          </ul>
        </>
      )}
    </div>
  );
}
