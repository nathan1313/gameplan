/**
 * /openspec — dashboard route.
 *
 * Lists active changes with status badges, lets the operator create
 * a new change, and shows the long-lived capability catalog on the
 * Specs tab. Version + Update-available affordance lives in the
 * header. Wired to the openspec bridge via openspecLoader.loadDashboard.
 *
 * Polling:
 *   The route also fires `openspecTick()` every 3 seconds while
 *   mounted (see polling tick effect below). On each tick we
 *   refresh the dashboard copy + planning-sessions list, but
 *   ONLY when the new tick reports a `last_planning_change_at`
 *   GREATER than the previous one — so a tick that arrives while
 *   the operator is typing in NewChangeForm doesn't clobber their
 *   input. Visibility-change refresh is suppressed during
 *   polling; they coexist when unmounted (the cross-tab return
 *   case). When `updateStart` is in flight, polling pauses
 *   itself and resumes on completion.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { ChangeCard } from "../components/ChangeCard";
import { NewChangeForm } from "../components/NewChangeForm";
import { loadDashboard, type DashboardData, type LoaderError } from "../lib/openspecLoader";
import { updateStart } from "../lib/openspec";
import { openspecTick, type OpenspecTick, type SpecSummary } from "../lib/openspecTick";

type Tab = "changes" | "specs";

/** Poll cadence. Held in a constant so the tests can mirror it. */
const TICK_INTERVAL_MS = 3000;

/**
 * Compare two ISO-8601 UTC second-precision strings. The bin (and
 * our `system_time_to_iso8601` helper) emits second-precision stamps,
 * so lexicographic and chronological compare match — `>` is fine.
 * Either side being `null` is treated as "older than any timestamp".
 */
function isStrictlyNewer(next: string | null, prev: string | null): boolean {
  if (next == null) return false;
  if (prev == null) return true;
  return next > prev;
}

export default function OpenSpec() {
  const [tab, setTab] = useState<Tab>("changes");
  const [data, setData] = useState<DashboardData | null>(null);
  const [error, setError] = useState<LoaderError | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshKey, setRefreshKey] = useState(0);

  const refresh = useCallback(() => setRefreshKey((k) => k + 1), []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    loadDashboard()
      .then((d) => {
        if (cancelled) return;
        setData(d);
      })
      .catch((e: LoaderError) => {
        if (cancelled) return;
        setError(e);
      })
      .finally(() => {
        if (cancelled) return;
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [refreshKey]);

  // ----- Polling tick state -----
  //
  // `tick` is the latest successful openspecTick() result. We hold
  // it in state so the dashboard re-renders when something changes
  // (a new change appeared, planning-sessions grew, the latest
  // version bumped). The `lastSeenPlanningChangeAt` ref remembers
  // what mtime we last applied to NewChangeForm so a tick arriving
  // while the operator is typing doesn't clobber their input --
  // see the gating logic in the polling effect below.
  const [tick, setTick] = useState<OpenspecTick | null>(null);
  const lastSeenPlanningChangeAtRef = useRef<string | null>(null);

  /**
   * `pollingPaused` is a ref (not state) because:
   *   - it gates the timer without itself causing a re-render;
   *   - updating it must be synchronous across the tick handler and
   *     the handleUpdate lifecycle so a tick in-flight when the
   *     update starts doesn't sneak through after pause.
   *
   * We expose `lastSeenPlanningChangeAtRef` and `pollingPausedRef`
   * to the polling effect below.
   */
  const pollingPausedRef = useRef(false);

  /**
   * Apply a fresh tick to the dashboard. The `next` arg should
   * already be the most recent response from openspecTick(). The
   * gating rule (clobber protection):
   *
   *   - If `next.last_planning_change_at` is STRICTLY GREATER than
   *     the previous tick's value, apply the snapshot wholesale.
   *   - Otherwise (next is older, or no mtime), DROP the snapshot
   *     and leave current `tick` state intact. This keeps the
   *     operator's in-flight edits in NewChangeForm intact when a
   *     poll arrives behind their typing -- the polling is for the
   *     LIST of changes, not for the user's input field.
   *
   * The asymmetric `>` (not `>=`) means equal timestamps are also
   * dropped -- a no-op tick should not change the UI.
   */
  const applyTick = useCallback((next: OpenspecTick) => {
    const prev = lastSeenPlanningChangeAtRef.current;
    if (!isStrictlyNewer(next.last_planning_change_at, prev)) {
      return;
    }
    lastSeenPlanningChangeAtRef.current = next.last_planning_change_at;
    setTick(next);
  }, []);

  /**
   * Polling effect — fires openspecTick() every TICK_INTERVAL_MS while
   * mounted. Pauses itself while `pollingPausedRef.current` is true
   * (e.g. when an update is in flight). Tears the interval down on
   * unmount. While unmounted, no timer runs.
   *
   * The state of the dashboard (changes list, version badge) is
   * re-derived from `tick` -- readers below consult `tick.changes`,
   * `tick.version_remote`, etc. alongside `data` from
   * loadDashboard(). Polling is ONLY the LIST refresh; the
   * existing manual refresh button + update flow are unchanged.
   */
  useEffect(() => {
    let cancelled = false;
    const tickOnce = async () => {
      if (pollingPausedRef.current) return;
      if (cancelled) return;
      try {
        const next = await openspecTick();
        if (cancelled) return;
        if (pollingPausedRef.current) return;
        applyTick(next);
      } catch {
        // Soft-failure: swallow and retry next interval. The Rust
        // side already collapses transient errors into empty ticks,
        // so a real reject here is unusual; the next 3-second tick
        // will recover.
      }
    };
    // Fire one immediately so the dashboard paints fast even when
    // the operator lands on the route cold.
    tickOnce();
    const handle = window.setInterval(tickOnce, TICK_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(handle);
    };
  }, [applyTick]);

  // Visibility-change refresh: the existing behavior is "fetch on
  // tab return". With polling active on the same route, the polling
  // effect already keeps the data fresh, so the visibility change
  // listener becomes a no-op while we're mounted. If the operator
  // returns to the route from another tab, the *unmounted* copy of
  // this listener (mounted by React Router on a fresh mount) takes
  // over and fires the regular refresh -- the cross-tab-return case
  // still works.
  useEffect(() => {
    const handler = () => {
      if (!document.hidden) refresh();
    };
    document.addEventListener("visibilitychange", handler);
    return () => document.removeEventListener("visibilitychange", handler);
  }, [refresh]);

  const updateAvailable =
    !!data && data.currentVersion !== data.latestVersion;

  // Streaming update state: the Rust side streams pnpm output as
  // Tauri events; we render them as a live log with a clear
  // running → done/failed transition.
  const [updateLog, setUpdateLog] = useState<string[]>([]);
  const [updatePhase, setUpdatePhase] = useState<
    "idle" | "running" | "done" | "failed"
  >("idle");
  const [updateFailReason, setUpdateFailReason] = useState<string | null>(null);
  const logRef = useRef<HTMLPreElement | null>(null);

  // H11: listeners registered in handleUpdate() must be torn down if
  // the component unmounts mid-update. We hold the unlistener fns in
  // a ref so the cleanup effect can reach them, and a cancelled flag
  // so late-firing events short-circuit setState instead of warning
  // about updating an unmounted component.
  const updateUnlistenersRef = useRef<Array<() => void>>([]);
  const updateCancelledRef = useRef(false);

  useEffect(() => {
    // Auto-scroll the log as lines arrive. scrollTo is absent in
    // jsdom — guard rather than special-case tests.
    const el = logRef.current;
    if (el && typeof el.scrollTo === "function") {
      el.scrollTo({ top: el.scrollHeight });
    }
  }, [updateLog]);

  // H11 cleanup: on unmount (or before a new handleUpdate run),
  // flush every registered unlistener and mark the previous run as
  // cancelled so any straggler events no-op their setState calls.
  useEffect(() => {
    return () => {
      updateCancelledRef.current = true;
      for (const u of updateUnlistenersRef.current) u();
      updateUnlistenersRef.current = [];
    };
  }, []);

  async function handleUpdate() {
    if (!data || !updateAvailable || updatePhase === "running") return;
    const target = data.latestVersion;
    // No window.confirm gate — Tauri's WKWebView silently swallows
    // JS dialogs, and the click would die here. The update is
    // idempotent (exact-pin pnpm add), so clicking starts it and
    // the live panel IS the feedback.
    setUpdateLog([]);
    setUpdateFailReason(null);
    setUpdatePhase("running");
    // Pause the 3-second polling while the pnpm update is in
    // flight. Two reasons:
    //   1. pnpm write to node_modules invalidates the bin's
    //      package.json; we don't want a tick in mid-update
    //      reporting a half-installed state.
    //   2. The TickEffect's interval would otherwise race with the
    //      loader's eventual setRefreshKey bump, producing two
    //      re-renders in flight.
    // Polling resumes on done/fail (or component unmount, which
    // tears the interval down anyway).
    pollingPausedRef.current = true;

    const { listen } = await import("@tauri-apps/api/event");
    // Wipe any leftover listeners from a previous run that didn't
    // get torn down (defensive — the effect cleanup should have done
    // it on unmount).
    for (const u of updateUnlistenersRef.current) u();
    updateUnlistenersRef.current = [];
    updateCancelledRef.current = false;

    updateUnlistenersRef.current.push(
      await listen<{ line: string; stream: string }>(
        "openspec-update://log",
        (e) => {
          if (updateCancelledRef.current) return;
          setUpdateLog((prev) => [...prev.slice(-500), e.payload.line]);
        },
      ),
    );
    /**
     * Resume the polling on either branch of update completion.
     * Centralized so we can never forget it on a future fork.
     */
    const resumePolling = () => {
      pollingPausedRef.current = false;
    };
    updateUnlistenersRef.current.push(
      await listen<{ success: boolean; version: string; error: string | null }>(
        "openspec-update://done",
        (e) => {
          if (updateCancelledRef.current) return;
          if (e.payload.success) {
            setUpdatePhase("done");
            setRefreshKey((k) => k + 1); // badge + version refresh
          } else {
            setUpdatePhase("failed");
            setUpdateFailReason(e.payload.error ?? "unknown error");
          }
          resumePolling();
          for (const u of updateUnlistenersRef.current) u();
          updateUnlistenersRef.current = [];
        },
      ),
    );
    try {
      await updateStart(target);
    } catch (e) {
      if (updateCancelledRef.current) return;
      resumePolling();
      for (const u of updateUnlistenersRef.current) u();
      updateUnlistenersRef.current = [];
      setUpdatePhase("failed");
      setUpdateFailReason(e instanceof Error ? e.message : String(e));
    }
  }

  function dismissUpdatePanel() {
    setUpdatePhase("idle");
    setUpdateLog([]);
    setUpdateFailReason(null);
  }

  return (
    <div className="space-y-4" data-testid="openspec-dashboard">
      <header className="flex items-center justify-between gap-4 rounded border border-border bg-card px-4 py-3">
        <div>
          <h2 className="text-2xl font-bold">OpenSpec</h2>
          {data ? (
            <p className="text-xs text-muted-foreground" data-testid="dashboard-version">
              vendored <span className="font-mono">{data.currentVersion}</span>
              {updateAvailable ? (
                <>
                  {" "}
                  <span
                    className="rounded bg-yellow-500 px-2 py-0.5 text-xs font-semibold text-black"
                    data-testid="update-badge"
                  >
                    Update available: {data.latestVersion}
                  </span>
                  <button
                    type="button"
                    className="ml-2 rounded border border-blue-600 bg-blue-600 px-2 py-0.5 text-xs font-semibold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-secondary"
                    disabled={updatePhase === "running"}
                    onClick={handleUpdate}
                    data-testid="update-button"
                  >
                    {updatePhase === "running" ? "Updating..." : "Update"}
                  </button>
                </>
              ) : null}
            </p>
          ) : null}
        </div>
        <button
          type="button"
          onClick={refresh}
          className="rounded border border-border bg-background px-3 py-1 text-sm text-foreground hover:bg-secondary"
          data-testid="dashboard-refresh"
        >
          Refresh
        </button>
      </header>

      {updatePhase !== "idle" ? (
        <div
          className="rounded border border-border bg-background"
          data-testid="update-panel"
        >
          <div className="flex items-center justify-between border-b border-border px-3 py-2">
            <span className="text-sm" data-testid="update-panel-status">
              {updatePhase === "running" ? (
                <span className="text-sky-300">updating openspec…</span>
              ) : updatePhase === "done" ? (
                <span className="text-green-400">
                  update complete ✓ — restart the app for the new bin
                </span>
              ) : (
                <span className="text-red-400">update failed ✗</span>
              )}
            </span>
            {updatePhase !== "running" ? (
              <button
                type="button"
                className="text-xs text-muted-foreground hover:underline"
                onClick={dismissUpdatePanel}
                data-testid="update-panel-dismiss"
              >
                dismiss
              </button>
            ) : null}
          </div>
          <pre
            ref={logRef}
            className="max-h-64 overflow-y-auto p-3 font-mono text-xs text-foreground"
            data-testid="update-panel-log"
          >
            {updateLog.length === 0 && updatePhase === "running"
              ? "starting pnpm…"
              : updateLog.join("\n")}
          </pre>
          {updatePhase === "failed" && updateFailReason ? (
            <p
              className="border-t border-red-800 bg-red-900/20 p-2 text-xs text-red-300"
              data-testid="update-panel-error"
            >
              {updateFailReason}
            </p>
          ) : null}
        </div>
      ) : null}

      {error ? (
        <p className="rounded border border-red-700 bg-red-900/30 p-3 text-sm text-red-300" data-testid="dashboard-error">
          Failed at <span className="font-mono">{error.stage}</span>: {error.message}
        </p>
      ) : null}

      {/* Polling-driven "active sessions" summary. Updates only when a
          tick arrives that is strictly newer than the previous tick
          (see applyTick's gate). When polling is paused (e.g. during
          updateStart) or the tick hasn't returned yet, the previous
          value holds. The block is purely informative; the operator
          could already see the changes list itself. */}
      {tick ? (
        <p
          className="text-xs text-muted-foreground"
          data-testid="openspec-tick-summary"
          data-tick-now={tick.now}
          data-planning-sessions={tick.planning_sessions.length}
        >
          tick @ <span className="font-mono">{tick.now}</span> |{" "}
          {tick.planning_sessions.length} active planning session
          {tick.planning_sessions.length === 1 ? "" : "s"}
        </p>
      ) : null}



      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="space-y-3 lg:col-span-2">
          <div className="flex gap-1 border-b border-border">
            <TabButton active={tab === "changes"} onClick={() => setTab("changes")} testId="tab-changes">
              Changes
            </TabButton>
            <TabButton active={tab === "specs"} onClick={() => setTab("specs")} testId="tab-specs">
              Specs
            </TabButton>
          </div>

          {loading && !data ? (
            <p className="text-sm text-muted-foreground" data-testid="dashboard-loading">
              Loading...
            </p>
          ) : tab === "changes" ? (
            data && data.changes.changes.length === 0 ? (
              <p className="rounded border border-border bg-card p-4 text-sm text-muted-foreground" data-testid="changes-empty">
                No active changes. Create one to get started.
              </p>
            ) : data ? (
              <ul className="space-y-2" data-testid="changes-list">
                {data.changes.changes.map((c) => (
                  <li key={c.name}>
                    <ChangeCard change={c} />
                  </li>
                ))}
              </ul>
            ) : null
          ) : data && data.specs.specs.length === 0 ? (
            <p className="rounded border border-border bg-card p-4 text-sm text-muted-foreground" data-testid="specs-empty">
              No long-lived specs yet.
            </p>
          ) : data ? (
            <ul className="space-y-1" data-testid="specs-list">
              {data.specs.specs.map((s) => (
                <li
                  key={s.id}
                  className="flex items-center justify-between rounded border border-border bg-card px-3 py-2 text-sm"
                  data-testid="specs-row"
                  data-spec-name={s.id}
                >
                  <span className="font-mono">{s.id}</span>
                  <span className="text-xs text-muted-foreground">
                    {s.requirementCount} requirement{s.requirementCount === 1 ? "" : "s"}
                  </span>
                </li>
              ))}
            </ul>
          ) : null}
        </div>

        <div className="lg:col-span-1">
          {/* Issue #122: disable while the changes list is still
              loading so the operator can't create a duplicate before
              they can see what already exists. */}
          <NewChangeForm onCreated={refresh} disabled={loading && !data} />
          {loading && !data ? (
            <p className="mt-2 text-xs text-muted-foreground" data-testid="new-change-loading">
              Loading existing changes…
            </p>
          ) : null}
        </div>
      </div>

      {/* Long-term specs (step 5 of the planning-workflow gap).
          Lives below the changes list + new-change-form grid.
          Reads `tick.specs` -- populated by the same 3-second tick
          that drives the rest of the dashboard, so this section
          stays fresh without an extra IPC round-trip. Each row is
          a link to /openspec/spec/<capability>; the indicators
          (`Δ` / `☑`) tell the operator which sibling files exist
          on disk before they click in. */}
      <section
        className="space-y-2"
        data-testid="long-term-specs-section"
      >
        <header className="flex items-baseline justify-between gap-2 border-b border-border pb-1">
          <h3 className="text-lg font-semibold">Long-term specs</h3>
          <span
            className="text-xs text-muted-foreground"
            data-testid="long-term-specs-count"
            data-count={tick?.specs.length ?? 0}
          >
            {tick?.specs.length ?? 0} capabilit{tick?.specs.length === 1 ? "y" : "ies"}
          </span>
        </header>
        {tick && tick.specs.length === 0 ? (
          <p
            className="rounded border border-border bg-card p-4 text-sm text-muted-foreground"
            data-testid="long-term-specs-empty"
          >
            No long-term specs archived yet. Archive a change via the wizard to populate this list.
          </p>
        ) : tick ? (
          <ul
            className="space-y-1"
            data-testid="long-term-specs-list"
          >
            {tick.specs.map((s) => (
              <LongTermSpecRow key={s.capability} spec={s} />
            ))}
          </ul>
        ) : null}
      </section>
    </div>
  );
}

/**
 * One row in the "Long-term specs" section. Renders a `<Link>` to
 * `/openspec/spec/<capability>` plus the indicator badges (`Δ` for
 * `has_delta`, `☑` for `has_tasks`) so the operator can scan the
 * list without opening each spec.
 */
function LongTermSpecRow({ spec }: { spec: SpecSummary }) {
  return (
    <li
      className="flex items-center justify-between rounded border border-border bg-card px-3 py-2 text-sm"
      data-testid="long-term-specs-row"
      data-spec-name={spec.capability}
      data-has-delta={spec.has_delta ? "true" : "false"}
      data-has-tasks={spec.has_tasks ? "true" : "false"}
    >
      <Link
        to={`/openspec/spec/${encodeURIComponent(spec.capability)}`}
        className="font-mono text-blue-400 hover:underline"
        data-testid="long-term-specs-link"
      >
        {spec.capability}
      </Link>
      <span className="flex items-center gap-2 text-xs text-muted-foreground">
        <span
          className="font-mono"
          data-testid="long-term-specs-delta-indicator"
          aria-label={spec.has_delta ? "delta.md present" : "no delta.md"}
          title={spec.has_delta ? "delta.md present" : "no delta.md"}
        >
          {spec.has_delta ? "Δ" : ""}
        </span>
        <span
          className="font-mono"
          data-testid="long-term-specs-tasks-indicator"
          aria-label={spec.has_tasks ? "tasks.md present" : "no tasks.md"}
          title={spec.has_tasks ? "tasks.md present" : "no tasks.md"}
        >
          {spec.has_tasks ? "☑" : ""}
        </span>
        {spec.updated_at ? (
          <span
            className="font-mono"
            data-testid="long-term-specs-updated-at"
            title={spec.updated_at}
          >
            {spec.updated_at}
          </span>
        ) : null}
      </span>
    </li>
  );
}

function TabButton({
  active,
  onClick,
  testId,
  children,
}: {
  active: boolean;
  onClick: () => void;
  testId: string;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      data-testid={testId}
      className={
        "rounded-t px-3 py-1 text-sm " +
        (active
          ? "border-b-2 border-blue-500 text-blue-300"
          : "text-muted-foreground hover:text-foreground")
      }
    >
      {children}
    </button>
  );
}
