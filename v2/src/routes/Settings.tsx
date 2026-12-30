/**
 * /settings — GUI settings.
 *
 * Issue #123 expansion. Settings is the operator's first stop for any
 * configuration; previously it was a single Projects root input plus
 * the SecretsWarning banner. Now surfaces:
 *
 * 1. Secrets status (via <SecretsWarning />, pre-existing).
 * 2. Default model picker — provider + model id from the same
 *    hermes catalog the profile editor uses. Persists to
 *    ~/.gameplan/gui-settings.yaml via the new set_default_model
 *    Tauri command.
 * 3. Projects root (pre-existing).
 *
 * Theme toggle is deferred — the v2 GUI has no dark/light theme
 * infrastructure yet (slate-* classes baked into every component),
 * so a toggle would require a global re-skin. Worth a separate
 * milestone.
 */

import { useEffect, useState } from "react";

import {
  getGuiSettings,
  setDefaultModel,
  setProjectsRoot,
  setTheme,
  type Theme,
} from "../lib/settingsLoader";
import SecretsWarning from "../components/SecretsWarning";
import { listHermesModels, type CatalogProvider } from "../lib/profilesLoader";
import { applyThemeClass, THEME_OPTIONS } from "../lib/theme";

export default function Settings() {
  const [root, setRoot] = useState("");
  const [defaultProvider, setDefaultProvider] = useState("");
  const [defaultModelId, setDefaultModelId] = useState("");
  const [loading, setLoading] = useState(true);
  const [status, setStatus] = useState<
    { kind: "idle" } | { kind: "saved" } | { kind: "error"; message: string }
  >({ kind: "idle" });

  // Catalog for the default-model selects. Same loader the profile
  // editor uses, so the operator sees the same set of providers.
  const [providers, setProviders] = useState<CatalogProvider[]>([]);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  // #140: theme picker state. Defaults to "dark" so the operator
  // gets the existing palette before settings resolve.
  const [theme, setThemeState] = useState<Theme>("dark");

  useEffect(() => {
    let cancelled = false;
    getGuiSettings()
      .then((s) => {
        if (cancelled) return;
        setRoot(s.projects_root ?? "");
        setDefaultProvider(s.default_model_provider ?? "");
        setDefaultModelId(s.default_model_id ?? "");
        const t = s.theme;
        if (t === "dark" || t === "light" || t === "system") {
          setThemeState(t);
        }
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    listHermesModels()
      .then((p) => {
        if (!cancelled) setProviders(p);
      })
      .catch((e) => {
        if (!cancelled) setCatalogError(String(e));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const selectedProvider =
    providers.find((p) => p.id === defaultProvider) ?? null;
  const modelList = selectedProvider?.models ?? [];

  async function handleSaveRoot() {
    setStatus({ kind: "idle" });
    try {
      const s = await setProjectsRoot(root.trim());
      setRoot(s.projects_root ?? "");
      setStatus({ kind: "saved" });
    } catch (e) {
      setStatus({
        kind: "error",
        message: e instanceof Error ? e.message : String(e),
      });
    }
  }

  async function handleSaveDefaultModel() {
    setStatus({ kind: "idle" });
    try {
      await setDefaultModel(defaultProvider, defaultModelId);
      setStatus({ kind: "saved" });
    } catch (e) {
      setStatus({
        kind: "error",
        message: e instanceof Error ? e.message : String(e),
      });
    }
  }

  function handleClearDefaultModel() {
    setDefaultProvider("");
    setDefaultModelId("");
  }

  return (
    <div className="max-w-xl space-y-6" data-testid="settings-page">
      <h2 className="text-2xl font-bold">Settings</h2>

      {/* Secrets status — issue #123, the original Settings already
          embedded this; we keep it where it is. */}
      <SecretsWarning />

      {/* #140: theme picker. The full slate-* re-skin is the
          next milestone; for now the toggle persists + flips a
          class on <html>, plus a CSS rule that re-paints the
          chrome. Per-route content keeps the existing dark
          palette so the toggle is observable but won't ship a
          partial re-skin. */}
      <section
        className="space-y-3 rounded border border-border bg-card p-4"
        data-testid="settings-theme"
      >
        <div>
          <h3 className="text-sm font-semibold text-foreground">Theme</h3>
          <p className="text-xs text-muted-foreground">
            Choose how the GUI shell is painted. Light mode flips the
            chrome background; per-page content keeps the dark palette
            until each component is migrated to semantic tokens.
          </p>
        </div>
        <div className="flex gap-2" role="radiogroup" aria-label="Theme">
          {THEME_OPTIONS.map((opt) => {
            const active = opt.value === theme;
            return (
              <button
                key={opt.value}
                type="button"
                role="radio"
                aria-checked={active}
                data-testid={`settings-theme-${opt.value}`}
                className={
                  active
                    ? "flex-1 rounded border border-sky-500 bg-sky-700 px-3 py-1 text-sm font-semibold text-white"
                    : "flex-1 rounded border border-border bg-background px-3 py-1 text-sm text-foreground hover:bg-secondary"
                }
                onClick={async () => {
                  setThemeState(opt.value);
                  applyThemeClass(opt.value);
                  try {
                    await setTheme(opt.value);
                  } catch (e) {
                    setStatus({
                      kind: "error",
                      message:
                        e instanceof Error ? e.message : String(e),
                    });
                  }
                }}
              >
                {opt.label}
              </button>
            );
          })}
        </div>
      </section>

      {/* Default model picker — issue #123. */}
      <section
        className="space-y-3 rounded border border-border bg-card p-4"
        data-testid="settings-default-model"
      >
        <div>
          <h3 className="text-sm font-semibold text-foreground">
            Default model
          </h3>
          <p className="mt-1 text-xs text-muted-foreground">
            Pre-fills the model picker when you launch a run. Override
            per-run as needed.
          </p>
        </div>
        {catalogError ? (
          <p className="text-xs text-red-400" data-testid="settings-catalog-error">
            catalog load failed: {catalogError} — pick from the dropdown
            anyway; entries you don't have will fail at run time.
          </p>
        ) : null}
        <div className="grid grid-cols-2 gap-3">
          <label className="block">
            <span className="text-xs text-muted-foreground">Provider</span>
            <select
              className="mt-1 w-full rounded border border-border bg-background px-2 py-1 text-sm text-foreground"
              data-testid="settings-default-provider"
              value={defaultProvider}
              onChange={(e) => {
                setDefaultProvider(e.target.value);
                setDefaultModelId(""); // reset model id when provider changes
              }}
              disabled={loading}
            >
              <option value="">— none —</option>
              {providers.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          <label className="block">
            <span className="text-xs text-muted-foreground">Model</span>
            <select
              className="mt-1 w-full rounded border border-border bg-background px-2 py-1 font-mono text-sm text-foreground"
              data-testid="settings-default-model-id"
              value={defaultModelId}
              onChange={(e) => setDefaultModelId(e.target.value)}
              disabled={loading || !defaultProvider}
            >
              <option value="">
                {defaultProvider ? "— pick model —" : "(pick a provider first)"}
              </option>
              {modelList.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name} — {m.id}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="flex items-center gap-3">
          <button
            type="button"
            className="rounded bg-blue-600 px-4 py-1 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
            onClick={handleSaveDefaultModel}
            disabled={loading}
            data-testid="settings-save-default-model"
          >
            Save default model
          </button>
          <button
            type="button"
            className="rounded border border-border px-3 py-1 text-xs text-foreground hover:bg-secondary disabled:opacity-50"
            onClick={handleClearDefaultModel}
            disabled={loading || (defaultProvider === "" && defaultModelId === "")}
            data-testid="settings-clear-default-model"
          >
            Clear
          </button>
        </div>
      </section>

      {/* Projects root — pre-existing. */}
      <section
        className="space-y-3 rounded border border-border bg-card p-4"
        data-testid="settings-projects-root"
      >
        <div>
          <h3 className="text-sm font-semibold text-foreground">Projects root</h3>
          <p className="mt-1 text-xs text-muted-foreground">
            Directory your project checkouts live under. Repo resolution
            searches <code>&lt;root&gt;/&lt;repo&gt;</code> first (then the
            legacy conventions: ~/projects, ~, ~/&lt;repo&gt;_repo,
            ~/dev). New clones land here, and runs pass it to the CLI as
            --project-dir.
          </p>
        </div>
        <input
          type="text"
          className="w-full rounded border border-border bg-background px-2 py-1 font-mono text-sm text-foreground"
          value={root}
          onChange={(e) => setRoot(e.target.value)}
          placeholder="/path/to/projects"
          disabled={loading}
          data-testid="projects-root-input"
        />
        <div className="flex items-center gap-3">
          <button
            type="button"
            className="rounded bg-blue-600 px-4 py-1 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
            onClick={handleSaveRoot}
            disabled={loading || root.trim() === ""}
            data-testid="settings-save"
          >
            Save
          </button>
          {status.kind === "saved" ? (
            <span className="text-xs text-green-400" data-testid="settings-saved">
              saved
            </span>
          ) : null}
          {status.kind === "error" ? (
            <span className="text-xs text-red-400" data-testid="settings-error">
              {status.message}
            </span>
          ) : null}
        </div>
      </section>

      {/* Keyboard shortcuts reference — issue #141. The v2 GUI has
          only a few real shortcuts (⌘K palette, Esc to dismiss).
          Listing them on Settings lets new operators discover the
          jump-to-anything modal without stumbling onto it. The list
          is short on purpose: if/when more shortcuts ship, add them
          here. */}
      <section
        className="space-y-3 rounded border border-border bg-card p-4"
        data-testid="settings-shortcuts"
      >
        <div>
          <h3 className="text-sm font-semibold text-foreground">
            Keyboard shortcuts
          </h3>
          <p className="mt-1 text-xs text-muted-foreground">
            Quick reference for the global shortcuts currently wired
            up. Most other interactions are mouse-driven.
          </p>
        </div>
        <table className="w-full text-sm" data-testid="shortcuts-table">
          <thead className="border-b border-border text-left text-xs text-muted-foreground">
            <tr>
              <th className="py-2 pr-4">Shortcut</th>
              <th className="py-2">Action</th>
            </tr>
          </thead>
          <tbody className="font-mono">
            <tr className="border-b border-border">
              <td className="py-2 pr-4" data-testid="shortcut-cmd-k">
                ⌘ K <span className="text-muted-foreground">(or Ctrl K)</span>
              </td>
              <td className="py-2 font-sans text-foreground">
                Open the command palette — jump to plans, profiles,
                runs, and open issues.
              </td>
            </tr>
            <tr className="border-b border-border">
              <td className="py-2 pr-4">Esc</td>
              <td className="py-2 font-sans text-foreground">
                Close the command palette, modals, and popovers.
              </td>
            </tr>
            <tr>
              <td className="py-2 pr-4">↑ / ↓</td>
              <td className="py-2 font-sans text-foreground">
                Navigate within the command palette (when open).
              </td>
            </tr>
          </tbody>
        </table>
      </section>
    </div>
  );
}
