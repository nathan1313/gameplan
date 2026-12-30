/**
 * CommandPalette — ⌘K jump-to-anything modal.
 *
 * Sources (loaded lazily on first open, in parallel):
 *   - static nav actions (the five surfaces)
 *   - profiles  → /profiles?q=<name> (seeded search)
 *   - plans     → /editor/<name>
 *   - runs      → /runs/<id> (most recent 20)
 *   - issues    → /issues/plan?repo=…&number=…
 *
 * Keyboard: type to filter (substring, case-insensitive), ↑/↓ to
 * move, Enter to go, Esc to close. Click works too.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import { listProfiles } from "../lib/profilesLoader";
import { listPlans } from "../lib/planLoader";
import { listRuns } from "../lib/runsLoader";
import { listOpenIssues } from "../lib/issuesLoader";

interface PaletteItem {
  label: string;
  hint: string; // right-aligned source tag
  to: string;
}

const NAV_ITEMS: PaletteItem[] = [
  { label: "Go to Editor", hint: "nav", to: "/editor" },
  { label: "Go to Profiles", hint: "nav", to: "/profiles" },
  { label: "Go to Runs", hint: "nav", to: "/runs" },
  { label: "Go to Issues", hint: "nav", to: "/issues" },
  { label: "Go to OpenSpec", hint: "nav", to: "/openspec" },
];

type CategoryState = "loading" | "loaded" | "empty" | "error";

export function CommandPalette({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [items, setItems] = useState<PaletteItem[]>(NAV_ITEMS);
  // Per-category load status (#120). Each is independent so one slow/
  // failing loader doesn't block the rest. When a category reports
  // "empty" or "error", the operator sees a per-category hint instead
  // of just "no matches" — they can tell whether plans exist or not.
  const [planState, setPlanState] = useState<CategoryState>("loading");
  const [profileState, setProfileState] = useState<CategoryState>("loading");
  const [runState, setRunState] = useState<CategoryState>("loading");
  const [issueState, setIssueState] = useState<CategoryState>("loading");
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    inputRef.current?.focus();
    let cancelled = false;
    const extra: PaletteItem[] = [];
    // Each source is independent: one slow/failing loader (gh issue
    // list across repos) must not block the rest.
    const add = (rows: PaletteItem[]) => {
      if (cancelled) return;
      extra.push(...rows);
      setItems([...NAV_ITEMS, ...extra]);
    };
    listProfiles()
      .then((ps) => {
        if (cancelled) return;
        add(ps.map((p) => ({ label: p.name, hint: "profile", to: `/profiles?q=${encodeURIComponent(p.name)}` })));
        setProfileState(ps.length === 0 ? "empty" : "loaded");
      })
      .catch(() => {
        if (!cancelled) setProfileState("error");
      });
    listPlans()
      .then((ns) => {
        if (cancelled) return;
        add(ns.map((n) => ({ label: n, hint: "plan", to: `/editor/${encodeURIComponent(n)}` })));
        setPlanState(ns.length === 0 ? "empty" : "loaded");
      })
      .catch(() => {
        if (!cancelled) setPlanState("error");
      });
    listRuns(20)
      .then((rs) => {
        if (cancelled) return;
        add(
          rs.map((r) => ({
            label: `${r.run_id.slice(0, 8)} — ${r.project}#${r.ticket_id} (${r.status})`,
            hint: "run",
            to: `/runs/${encodeURIComponent(r.run_id)}`,
          })),
        );
        setRunState(rs.length === 0 ? "empty" : "loaded");
      })
      .catch(() => {
        if (!cancelled) setRunState("error");
      });
    listOpenIssues()
      .then((is) => {
        if (cancelled) return;
        add(
          is.map((i) => ({
            label: `#${i.number} ${i.title}`,
            hint: i.repo,
            to: `/issues/plan?repo=${encodeURIComponent(i.repo)}&number=${i.number}`,
          })),
        );
        setIssueState(is.length === 0 ? "empty" : "loaded");
      })
      .catch(() => {
        if (!cancelled) setIssueState("error");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items;
    return items.filter(
      (i) =>
        i.label.toLowerCase().includes(q) || i.hint.toLowerCase().includes(q),
    );
  }, [items, query]);

  // Keep the active row in range as the filter changes.
  useEffect(() => {
    setActive(0);
  }, [query]);

  function go(item: PaletteItem) {
    onClose();
    navigate(item.to);
  }

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === "Escape") {
      e.preventDefault();
      onClose();
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((a) => Math.min(a + 1, filtered.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((a) => Math.max(a - 1, 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      const item = filtered[active];
      if (item) go(item);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/60 pt-24"
      onClick={onClose}
      data-testid="palette-overlay"
    >
      <div
        className="w-full max-w-xl rounded-lg border border-border bg-background shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <input
          ref={inputRef}
          type="text"
          className="w-full rounded-t-lg border-b border-border bg-background px-4 py-3 text-sm text-foreground outline-none"
          placeholder="Jump to profile, plan, run, issue…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={onKeyDown}
          data-testid="palette-input"
        />
        <ul className="max-h-80 overflow-y-auto py-1" data-testid="palette-list">
          {filtered.length === 0 ? (
            <li className="px-4 py-3 text-sm text-muted-foreground" data-testid="palette-empty">
              no matches
            </li>
          ) : (
            filtered.map((item, i) => (
              <li key={`${item.hint}-${item.label}`}>
                <button
                  type="button"
                  className={`flex w-full items-center gap-3 px-4 py-2 text-left text-sm ${
                    i === active
                      ? "bg-card text-foreground"
                      : "text-foreground hover:bg-card/50"
                  }`}
                  onClick={() => go(item)}
                  onMouseEnter={() => setActive(i)}
                  data-testid="palette-item"
                  data-active={i === active || undefined}
                >
                  <span className="flex-1 truncate">{item.label}</span>
                  <span className="font-mono text-xs text-muted-foreground">{item.hint}</span>
                </button>
              </li>
            ))
          )}
          {/* Per-category empty/error hints (#120). Always visible
              regardless of filter so the operator can tell whether
              data is missing vs their query was wrong. These sit below
              the items list, never blocking active matches. */}
          {(planState === "empty" || planState === "error") ? (
            <li className="border-t border-border px-4 py-2 text-sm text-muted-foreground" data-testid="palette-hint-plans">
              {planState === "empty"
                ? "no plans yet — `gameplan plan new <name>` to create one"
                : "plans: failed to load"}
            </li>
          ) : null}
          {(runState === "empty" || runState === "error") ? (
            <li className="border-t border-border px-4 py-2 text-sm text-muted-foreground" data-testid="palette-hint-runs">
              {runState === "empty"
                ? "no runs yet — `gameplan run <plan> ...` to launch one"
                : "runs: failed to load"}
            </li>
          ) : null}
          {(profileState === "empty" || profileState === "error") ? (
            <li className="border-t border-border px-4 py-2 text-sm text-muted-foreground" data-testid="palette-hint-profiles">
              {profileState === "empty"
                ? "no profiles yet — `gameplan profile new <name>` to create one"
                : "profiles: failed to load"}
            </li>
          ) : null}
          {(issueState === "empty" || issueState === "error") ? (
            <li className="border-t border-border px-4 py-2 text-sm text-muted-foreground" data-testid="palette-hint-issues">
              {issueState === "empty"
                ? "no issues found — check your repo config"
                : "issues: failed to load"}
            </li>
          ) : null}
        </ul>
      </div>
    </div>
  );
}
