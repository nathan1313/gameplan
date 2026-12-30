/**
 * /runs — live + historical run view.
 *
 * Subscribes to the Tauri list_runs command. Auto-refreshes every 5
 * seconds while any run is in 'running' state. Stops on all-terminal.
 *
 * The list limit (50) is a hardcoded default for v2.6.4. A "show more"
 * pagination is a follow-on.
 */

import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { listRuns } from "../lib/runsLoader";
import type { Run } from "../lib/types";
import { RunRow } from "../components/RunRow";

const REFRESH_INTERVAL_MS = 5_000;

/**
 * Cost rollup strip: what the visible runs cost today / this week /
 * in total. Client-side over the fetched window (last 50) — the
 * per-run ledger rows already feed cost_usd.
 */
function CostRollup({ runs }: { runs: Run[] }) {
  const totals = useMemo(() => {
    const now = Date.now();
    const dayMs = 24 * 60 * 60 * 1000;
    // "Today" in UTC — run timestamps are ISO 8601 UTC.
    const todayStart = new Date(new Date(now).toISOString().slice(0, 10)).getTime();
    let today = 0;
    let week = 0;
    let all = 0;
    for (const r of runs) {
      const t = Date.parse(r.started_at);
      all += r.cost_usd;
      if (!Number.isNaN(t)) {
        if (t >= todayStart) today += r.cost_usd;
        if (t >= now - 7 * dayMs) week += r.cost_usd;
      }
    }
    return { today, week, all };
  }, [runs]);

  const fmt = (n: number) => `$${n.toFixed(4).replace(/0+$/, "").replace(/\.$/, "")}`;
  return (
    <div
      className="flex gap-4 rounded border border-border bg-card/50 px-3 py-2 text-xs text-foreground"
      data-testid="cost-rollup"
    >
      <span data-testid="cost-today">today: {fmt(totals.today)}</span>
      <span data-testid="cost-week">this week: {fmt(totals.week)}</span>
      <span data-testid="cost-all">shown (last {runs.length}): {fmt(totals.all)}</span>
    </div>
  );
}

export default function Runs() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setInterval> | null = null;

    async function fetchOnce() {
      try {
        const result = await listRuns(50);
        if (cancelled) return;
        setRuns(result);
        setError(null);
        // Schedule the next poll if any run is still running.
        if (timer) {
          clearInterval(timer);
          timer = null;
        }
        if (result.some((r) => r.status === "running" || r.status === "cancel_requested")) {
          timer = setInterval(fetchOnce, REFRESH_INTERVAL_MS);
        }
      } catch (e) {
        if (cancelled) return;
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    fetchOnce();
    return () => {
      cancelled = true;
      if (timer) clearInterval(timer);
    };
  }, []);

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-2xl font-bold">Runs</h2>
        <span className="text-sm text-muted-foreground" data-testid="runs-status">
          {loading
            ? "loading..."
            : error
              ? `error: ${error}`
              : `${runs.length} run${runs.length === 1 ? "" : "s"}`}
        </span>
      </div>
      {!loading && !error && runs.length > 0 ? (
        <CostRollup runs={runs} />
      ) : null}
      {/* #137: three terminal states.
          - runs loaded and non-empty: show the table.
          - runs loaded but empty AND no error: show the onboarding empty card.
          - error fetching runs: show an error-specific empty card so the
            operator gets a real message instead of "headers but no rows"
            (the persona observed exactly that when listRuns rejected). */}
      {runs.length === 0 && !loading ? (
        error ? (
          <div
            className="rounded border border-red-700 bg-red-900/30 p-6 text-red-200"
            data-testid="runs-error"
          >
            <p className="text-sm font-semibold">Failed to load runs</p>
            <p className="mt-2 text-xs text-red-300">{error}</p>
            <p className="mt-3 text-xs text-red-400">
              In browser preview mode (pnpm dev), Tauri commands are
              unavailable — use the desktop build to see live runs, or
              run from the CLI:{" "}
              <code className="rounded bg-red-950 px-1 py-0.5 font-mono text-red-100">
                gameplan runs list
              </code>
              .
            </p>
          </div>
        ) : (
          <div
            className="rounded border border-border bg-card/30 p-6 text-foreground"
            data-testid="runs-empty"
          >
            <p className="text-sm">No runs yet. Run a gameplan to populate this view.</p>
            <p className="mt-2 text-xs text-muted-foreground">
              Two paths to your first run:
            </p>
            <ol className="mt-1 list-decimal pl-6 text-xs text-muted-foreground">
              <li>
                Open <Link to="/issues" className="text-blue-400 underline" data-testid="runs-empty-issues-link">Issues</Link>, pick
                a ticket, and click <strong>Run</strong>. The dashboard
                will populate as soon as the v1 runner writes its first row.
              </li>
              <li>
                Or run from the CLI:{" "}
                <code className="rounded bg-background px-1 py-0.5 text-foreground">
                  gameplan run example-default --project example/project --ticket 1
                </code>
                . The dashboard reads the same SQLite DB, so a CLI run
                appears here immediately.
              </li>
            </ol>
            <p className="mt-3 text-xs text-muted-foreground">
              If a run fails at secret load, check{" "}
              <Link to="/settings" className="text-blue-400 underline" data-testid="runs-empty-settings-link">Settings</Link>{" "}
              — the GUI detects missing .env.secrets and offers a one-click
              fix.
            </p>
          </div>
        )
      ) : (
        <table className="w-full text-sm" data-testid="runs-table">
          <thead className="border-b border-border text-left">
            <tr>
              <th className="px-3 py-2">run_id</th>
              <th className="px-3 py-2">project</th>
              <th className="px-3 py-2">ticket</th>
              <th className="px-3 py-2">status</th>
              <th className="px-3 py-2 text-right">cost</th>
              <th className="px-3 py-2">started</th>
              <th className="px-3 py-2 text-right">actions</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => (
              <RunRow key={r.run_id} run={r} />
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}