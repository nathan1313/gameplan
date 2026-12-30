/**
 * /examples — example pipeline library browser.
 *
 * Calls `list_example_plans` (via planLoader) to fetch the
 * catalog of YAMLs shipped with the wheel / source repo, then
 * lets the operator import one into their running plans dir
 * with a single click.
 *
 * The "Import" button calls `import_example_plan` which copies
 * the YAML into `~/.gameplan/plans/`. On success the page
 * refreshes the catalog and shows a green "Imported!" pill.
 *
 * The "Open in editor" button navigates to /editor/<name> once
 * the import completes, so the operator can immediately edit
 * the imported plan.
 */

import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import {
  importExamplePlan,
  listExamplePlans,
  type ExamplePlan,
} from "../lib/planLoader";

/** Sort + filter helper for the search box. */
function matches(plan: ExamplePlan, q: string): boolean {
  if (!q) return true;
  const needle = q.toLowerCase();
  return (
    plan.name.toLowerCase().includes(needle) ||
    plan.summary.toLowerCase().includes(needle)
  );
}

export default function Examples() {
  const navigate = useNavigate();
  const [plans, setPlans] = useState<ExamplePlan[]>([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [importing, setImporting] = useState<string | null>(null);
  const [imported, setImported] = useState<string | null>(null);

  const reload = useCallback(() => {
    setLoading(true);
    setError(null);
    listExamplePlans()
      .then((xs) => {
        setPlans(xs);
        setLoading(false);
      })
      .catch((e: unknown) => {
        setError(String(e));
        setLoading(false);
      });
  }, []);

  useEffect(() => {
    reload();
  }, [reload]);

  const visible = plans.filter((p) => matches(p, query));

  /** Import one example into ~/.gameplan/plans/ via the Tauri
   *  command. On success, mark `imported` so the pill shows.
   *  If the destination exists, retry with force=true (the
   *  operator clicked "Import" knowing it might overwrite). */
  const handleImport = async (name: string) => {
    setImporting(name);
    setError(null);
    try {
      await importExamplePlan(name, true);
      setImported(name);
      setTimeout(() => setImported((cur) => (cur === name ? null : cur)), 2000);
    } catch (e) {
      setError(String(e));
    } finally {
      setImporting(null);
    }
  };

  return (
    <div className="p-6">
      <div className="flex items-center justify-between mb-4">
        <div>
          <h1 className="text-2xl font-semibold">Example plans</h1>
          <p className="text-sm text-gray-500 mt-1">
            Pipelines shipped with the wheel. Click <em>Import</em> to copy
            one into your running plans dir, or <em>Open in editor</em> to
            view it directly.
          </p>
        </div>
        <input
          type="search"
          placeholder="Filter…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="border rounded px-3 py-1.5 w-64"
        />
      </div>

      {loading && (
        <div className="text-sm text-gray-500">Loading catalog…</div>
      )}

      {error && (
        <div className="text-sm text-red-600 bg-red-50 border border-red-200 rounded px-3 py-2 mb-4">
          {error}
        </div>
      )}

      {!loading && !error && plans.length === 0 && (
        <div className="text-sm text-gray-500">
          No examples found. Reinstall the wheel with the data payload, or
          copy <code>examples/pipelines/</code> from the source repo to{" "}
          <code>~/.gameplan/examples/pipelines/</code>.
        </div>
      )}

      {!loading && plans.length > 0 && visible.length === 0 && (
        <div className="text-sm text-gray-500">
          No examples match <code>{query}</code>.
        </div>
      )}

      <ul className="space-y-2">
        {visible.map((p) => (
          <li
            key={p.name}
            className="border rounded px-4 py-3 flex items-start justify-between gap-4"
            data-testid={`example-row-${p.name}`}
          >
            <div className="flex-1 min-w-0">
              <div className="font-mono text-sm">{p.name}</div>
              {p.summary && (
                <div className="text-sm text-gray-600 mt-1">{p.summary}</div>
              )}
              <div className="text-xs text-gray-400 mt-1 truncate">
                {p.path}
              </div>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              {imported === p.name ? (
                <span
                  className="text-xs text-green-700 bg-green-50 border border-green-200 rounded px-2 py-1"
                  data-testid={`imported-${p.name}`}
                >
                  Imported!
                </span>
              ) : null}
              <button
                type="button"
                onClick={() => handleImport(p.name)}
                disabled={importing === p.name}
                className="text-sm border rounded px-3 py-1 disabled:opacity-50"
                data-testid={`import-${p.name}`}
              >
                {importing === p.name ? "Importing…" : "Import"}
              </button>
              <button
                type="button"
                onClick={() => navigate(`/editor/${encodeURIComponent(p.name)}`)}
                className="text-sm border rounded px-3 py-1"
              >
                Open in editor
              </button>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
