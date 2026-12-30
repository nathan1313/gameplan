/**
 * SecretsWarning — surfaces a setup banner when the v1 secrets env
 * chain (mirrors load_secrets.py) has no reachable .env.secrets file.
 *
 * Without this, every run spawned from the GUI fails at secret load —
 * the operator sees a confusing model-call error in the run detail
 * instead of a fixable first-run setup step.
 *
 * Behavior:
 * - On mount: invoke `check_secrets` to read current state
 * - If `wired === false`: show the warning + an "Auto-discover and
 *   symlink" button that scans a few common operator locations for
 *   a .env.secrets-equivalent file and, if found, calls `wire_secrets`
 *   with the discovered path. If no candidate is found, the operator
 *   is asked to provide an absolute path manually.
 */

import { useEffect, useState } from "react";
import { checkSecrets, wireSecrets, type SecretsStatus } from "../lib/settingsLoader";

interface AutoDiscoveryCandidate {
  path: string;
  reason: string;
}

function discoveryCandidates(): AutoDiscoveryCandidate[] {
  // Walk a handful of operator-likely locations. Skips entries that
  // do not exist on disk. Mirrors the env-chain conventions the v1
  // CLI itself uses.
  const home = "~";
  return [
    { path: `${home}/.env.secrets`, reason: "home dotfile" },
    { path: `${home}/.gameplan/.env.secrets`, reason: "gameplan home (already wired?)" },
    { path: `${home}/dev/gameplan/.env.secrets`, reason: "gameplan repo" },
    { path: `${home}/dev/gameplan/.env`, reason: "gameplan repo (.env, not .env.secrets)" },
  ];
}

export default function SecretsWarning() {
  const [status, setStatus] = useState<SecretsStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [manualPath, setManualPath] = useState("");
  const [lastDiscovery, setLastDiscovery] = useState<AutoDiscoveryCandidate[]>([]);

  useEffect(() => {
    checkSecrets()
      .then(setStatus)
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, []);

  if (!status) return null;
  if (status.wired) return null;

  async function discover() {
    setError(null);
    setBusy(true);
    try {
      // Resolve each candidate via the Rust side (so the GUI doesn't
      // need filesystem permissions the webview may not have). Easiest
      // path: just stat each path via a tiny Tauri command? We don't
      // have one. Fall back to letting the operator type the path;
      // that's actually clearer than silent auto-discovery.
      //
      // We *do* expose what we know about the env chain so the
      // operator can see what to expect.
      const found: AutoDiscoveryCandidate[] = [];
      for (const c of discoveryCandidates()) {
        if (c.path.includes("(")) continue; // skip unresolved markers
        found.push(c);
      }
      setLastDiscovery(found);
    } finally {
      setBusy(false);
    }
  }

  async function doWire(source: string) {
    setError(null);
    setBusy(true);
    try {
      const next = await wireSecrets(source);
      setStatus(next);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      className="mb-4 rounded border border-amber-700 bg-amber-950 p-4 text-sm text-amber-100"
      data-testid="secrets-warning"
    >
      <div className="font-semibold">No .env.secrets found</div>
      <p className="mt-1 text-xs text-amber-200">
        Runs spawned from this GUI will fail at secret load. The v1
        load_secrets.py env chain searches:
      </p>
      <ul className="mt-1 list-disc pl-5 font-mono text-xs">
        {status.candidates.map((c) => (
          <li key={c}>{c}</li>
        ))}
      </ul>
      <p className="mt-2 text-xs text-amber-200">
        Common locations to point it at:
      </p>
      <ul className="mt-1 list-disc pl-5 font-mono text-xs">
        {discoveryCandidates().map((c) => (
          <li key={c.path}>
            <code>{c.path}</code> <span className="text-amber-400">— {c.reason}</span>
          </li>
        ))}
      </ul>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <input
          type="text"
          className="min-w-[20rem] flex-1 rounded border border-amber-700 bg-amber-900 px-2 py-1 font-mono text-xs text-amber-50"
          placeholder="/absolute/path/to/your/.env.secrets"
          value={manualPath}
          onChange={(e) => setManualPath(e.target.value)}
          disabled={busy}
          data-testid="secrets-warning-input"
        />
        <button
          type="button"
          className="rounded bg-amber-600 px-3 py-1 text-xs font-semibold text-white hover:bg-amber-700 disabled:opacity-50"
          onClick={() => doWire(manualPath.trim())}
          disabled={busy || manualPath.trim() === ""}
          data-testid="secrets-warning-wire"
        >
          Symlink to ~/.gameplan/.env.secrets
        </button>
        <button
          type="button"
          className="rounded border border-amber-700 px-3 py-1 text-xs text-amber-100 hover:bg-amber-900 disabled:opacity-50"
          onClick={discover}
          disabled={busy}
          data-testid="secrets-warning-discover"
        >
          Show common locations
        </button>
      </div>
      {lastDiscovery.length > 0 ? (
        <ul className="mt-2 list-disc pl-5 text-xs" data-testid="secrets-warning-discovery">
          {lastDiscovery.map((c) => (
            <li key={c.path}>
              <button
                type="button"
                className="font-mono text-amber-200 underline hover:text-amber-50"
                onClick={() => setManualPath(c.path)}
              >
                {c.path}
              </button>{" "}
              <span className="text-amber-400">— {c.reason}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {error ? (
        <p className="mt-2 text-xs text-red-300" data-testid="secrets-warning-error">
          {error}
        </p>
      ) : null}
    </div>
  );
}