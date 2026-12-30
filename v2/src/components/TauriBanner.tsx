/**
 * TauriBanner — global "preview mode" warning for the v2 GUI.
 *
 * Issue #118. When the user runs `pnpm dev` (browser preview, no
 * Tauri runtime), every Tauri `invoke()` call throws "Cannot read
 * properties of undefined (reading 'invoke')". The prior behavior
 * was to surface that raw error verbatim on every page that needed
 * data. This banner replaces that with a single, dismissable
 * message at the top of the page.
 *
 * Detection: we attempt a no-op probe (`invoke('ping')`) once on
 * mount. If it resolves, we're in Tauri and the banner stays hidden.
 * If it throws the "invoke is undefined" sentinel, we flip into
 * preview mode.
 *
 * Dismissal: per-session (lives in component state, not localStorage).
 * The operator can hide it; navigating pages doesn't bring it back.
 */

import { useEffect, useState } from "react";

type Mode = "unknown" | "tauri" | "preview";

// Tauri sets window.__TAURI_INTERNALS__ on its webview window object
// when running inside the Tauri shell. The browser preview (pnpm dev)
// does not set it. This is the most reliable cross-version signal —
// Tauri 1.x used __TAURI__, Tauri 2.x uses __TAURI_INTERNALS__.
// We accept either to be future-friendly.
declare global {
  interface Window {
    __TAURI__?: unknown;
    __TAURI_INTERNALS__?: unknown;
  }
}

function detectTauri(): boolean {
  if (typeof window === "undefined") return false;
  return Boolean(window.__TAURI_INTERNALS__ || window.__TAURI__);
}

interface Props {
  children: React.ReactNode;
}

export function TauriBanner({ children }: Props) {
  const [mode, setMode] = useState<Mode>("unknown");
  const [dismissed, setDismissed] = useState(false);

  useEffect(() => {
    setMode(detectTauri() ? "tauri" : "preview");
  }, []);

  // Render: just children while we don't know, or while in tauri mode.
  if (mode !== "preview" || dismissed) {
    return <>{children}</>;
  }

  return (
    <>
      <div
        className="mb-4 flex items-start gap-3 rounded border border-yellow-600 bg-yellow-900/40 p-3 text-sm text-yellow-100"
        data-testid="tauri-preview-banner"
        role="status"
      >
        <span className="font-bold">Preview mode:</span>
        <span className="flex-1">
          Cannot connect to the Tauri runtime. Run{" "}
          <code className="rounded bg-yellow-950 px-1 py-0.5 font-mono text-xs">
            pnpm tauri dev
          </code>{" "}
          for a full preview, or{" "}
          <code className="rounded bg-yellow-950 px-1 py-0.5 font-mono text-xs">
            pnpm tauri build
          </code>{" "}
          for a packaged app. Pages that need backend data will be empty
          until then.
        </span>
        <button
          type="button"
          onClick={() => setDismissed(true)}
          className="rounded px-2 py-0.5 text-xs hover:bg-yellow-800"
          data-testid="dismiss-tauri-banner"
          aria-label="Dismiss preview banner"
        >
          ✕
        </button>
      </div>
      {children}
    </>
  );
}

/**
 * Lightweight hook for components that want to know whether we're in
 * preview mode without subscribing to the banner's local state.
 * Returns `null` while the probe is in flight, "tauri" or "preview"
 * once known.
 */
export function useTauriMode(): Mode {
  const [mode, setMode] = useState<Mode>("unknown");
  useEffect(() => {
    setMode(detectTauri() ? "tauri" : "preview");
  }, []);
  return mode;
}
