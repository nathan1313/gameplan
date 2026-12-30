/**
 * #154: footer that shows the gameplan version.
 *
 * Calls `appVersion()` on mount and renders the returned string.
 * Caches the value in localStorage so subsequent mounts are
 * instant (the Tauri invoke only happens when the cached value
 * is missing).
 */
import { useEffect, useState } from "react";
import { appVersion } from "../lib/versionLoader";

const STORAGE_KEY = "gameplan:version";

export default function VersionFooter() {
  const [version, setVersion] = useState<string | null>(() => {
    try {
      return localStorage.getItem(STORAGE_KEY);
    } catch {
      return null;
    }
  });

  useEffect(() => {
    let cancelled = false;
    appVersion().then((v) => {
      if (cancelled) return;
      setVersion(v);
      try {
        localStorage.setItem(STORAGE_KEY, v);
      } catch {
        /* ignore quota errors */
      }
    });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <footer
      className="mt-auto px-4 py-2 text-xs text-muted-foreground"
      data-testid="version-footer"
      data-version={version ?? ""}
    >
      gameplan {version ?? "loading…"}
    </footer>
  );
}
