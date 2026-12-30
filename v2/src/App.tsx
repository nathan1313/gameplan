import { useEffect, useRef, useState } from "react";
import { NavLink, Navigate, Route, Routes } from "react-router-dom";
import {
  isPermissionGranted,
  requestPermission,
  sendNotification,
} from "@tauri-apps/plugin-notification";
import Editor from "./routes/Editor";
import Examples from "./routes/Examples";
import Profiles from "./routes/Profiles";
import Runs from "./routes/Runs";
import RunDetail from "./routes/RunDetail";
import Issues from "./routes/Issues";
import IssuePlanner from "./routes/IssuePlanner";
import OpenSpec from "./routes/OpenSpec";
import OpenSpecEditor from "./routes/OpenSpecEditor";
import SpecDetail from "./routes/SpecDetail";
import Settings from "./routes/Settings";
import { CommandPalette } from "./components/CommandPalette";
import SecretsWarning from "./components/SecretsWarning";
import { TauriBanner } from "./components/TauriBanner";
import VersionFooter from "./components/VersionFooter";
import { listRuns } from "./lib/runsLoader";

const NAV_ITEMS: ReadonlyArray<{ to: string; label: string }> = [
  { to: "/editor", label: "Editor" },
  { to: "/examples", label: "Examples" },
  { to: "/profiles", label: "Profiles" },
  { to: "/runs", label: "Runs" },
  { to: "/issues", label: "Issues" },
  { to: "/openspec", label: "OpenSpec" },
  { to: "/settings", label: "Settings" },
];

/**
 * Top-level routing for the gameplan-ui React app.
 *
 * Four surfaces — DAG editor, profile editor, run dashboard,
 * issue browser — with a nav bar so the operator can click
 * between them. The Runs NavLink intentionally uses non-`end`
 * matching so it stays highlighted on /runs/:runId detail pages.
 */
export default function App() {
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [runningCount, setRunningCount] = useState(0);

  // ⌘K / ctrl-K toggles the command palette from anywhere.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Running-runs badge on the Runs nav tab: a hive can run for
  // ten-plus minutes; the operator should see activity from any
  // surface without opening the dashboard. The same poll watches
  // for active → terminal transitions and posts a macOS
  // notification, so a finished (or failed) run finds the operator
  // even in another window.
  const prevStatuses = useRef<Map<string, string>>(new Map());
  useEffect(() => {
    let cancelled = false;
    // Ask once on startup; if the operator denies, notifications
    // silently stay off (the badge keeps working).
    (async () => {
      try {
        if (!(await isPermissionGranted())) await requestPermission();
      } catch {
        /* not in a Tauri context (tests) or denied */
      }
    })();

    function poll() {
      listRuns(20)
        .then((runs) => {
          if (cancelled) return;
          setRunningCount(
            runs.filter(
              (r) => r.status === "running" || r.status === "cancel_requested",
            ).length,
          );
          for (const r of runs) {
            const prev = prevStatuses.current.get(r.run_id);
            const wasActive =
              prev === "running" || prev === "cancel_requested";
            const isActive =
              r.status === "running" || r.status === "cancel_requested";
            if (wasActive && !isActive) {
              sendNotification({
                title: `run ${r.status}`,
                body: `${r.project}#${r.ticket_id} — ${r.run_id.slice(0, 8)} ($${r.cost_usd.toFixed(3)})`,
              });
            }
            prevStatuses.current.set(r.run_id, r.status);
          }
        })
        .catch(() => {});
    }
    poll();
    const timer = setInterval(poll, 10000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, []);

  return (
    <div className="chrome min-h-screen bg-background text-foreground">
      <header className="flex items-center gap-6 border-b border-border p-4">
        <h1 className="text-xl font-bold">gameplan ui</h1>
        <nav className="flex gap-1" data-testid="app-nav">
          {NAV_ITEMS.map(({ to, label }) => (
            <NavLink
              key={to}
              to={to}
              data-testid={`nav-${label.toLowerCase()}`}
              className={({ isActive }) =>
                "nav-link rounded px-3 py-1 text-sm " +
                (isActive
                  ? "bg-blue-600 font-semibold text-white"
                  : "text-foreground hover:bg-card")
              }
            >
              {label}
              {label === "Runs" && runningCount > 0 ? (
                <span
                  className="ml-1 rounded-full bg-green-600 px-1.5 text-xs font-bold text-white"
                  data-testid="runs-badge"
                >
                  {runningCount}
                </span>
              ) : null}
            </NavLink>
          ))}
        </nav>
        <button
          type="button"
          className="ml-auto rounded border border-border px-2 py-1 font-mono text-xs text-muted-foreground hover:bg-card"
          onClick={() => setPaletteOpen(true)}
          data-testid="open-palette"
        >
          ⌘K
        </button>
      </header>
      <main className="p-6">
        <SecretsWarning />
        <TauriBanner>
          <Routes>
          {/* #139: `/` was the Editor route, which is the most likely
              to fail (no plans yet → empty state, broken profile
              resolution). Redirect to /runs so operators opening
              the app land on something useful — recent activity.
              They can still navigate to /editor via the nav rail. */}
          <Route path="/" element={<Navigate to="/runs" replace />} />
          <Route path="/editor" element={<Editor />} />
          <Route path="/examples" element={<Examples />} />
          <Route path="/editor/:name" element={<Editor />} />
          <Route path="/profiles" element={<Profiles />} />
          <Route path="/runs" element={<Runs />} />
          <Route path="/runs/:runId" element={<RunDetail />} />
          <Route path="/issues" element={<Issues />} />
          <Route path="/issues/plan" element={<IssuePlanner />} />
          <Route path="/openspec" element={<OpenSpec />} />
          <Route path="/openspec/editor/:changeName" element={<OpenSpecEditor />} />
          <Route path="/openspec/spec/:capability" element={<SpecDetail />} />
          <Route path="/settings" element={<Settings />} />
        </Routes>
        </TauriBanner>
      </main>
      {paletteOpen ? <CommandPalette onClose={() => setPaletteOpen(false)} /> : null}
      <VersionFooter />
    </div>
  );
}
