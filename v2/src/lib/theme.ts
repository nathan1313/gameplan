/**
 * Theme helpers — issue #140.
 *
 * The full slate-* re-skin is a separate milestone. For now we
 *  - persist the operator's choice (dark | light | system) via Tauri
 *  - apply it as a class on `<html>` so the toggle is observable
 *  - ship CSS rules that re-paint the chrome (App shell, nav, body)
 *    under `html.light` so the flip is visible.
 *
 * Per-route content keeps its dark palette until each component is
 * ported to semantic tokens (bg-background / text-foreground). The
 * `chrome` class names the App.tsx outer wrappers so the global
 * rules can target them without touching the rest of the tree.
 */
import type { Theme } from "./settingsLoader";

export const THEME_OPTIONS: { value: Theme; label: string }[] = [
  { value: "dark", label: "Dark" },
  { value: "light", label: "Light" },
  { value: "system", label: "System" },
];

/**
 * Resolve a stored theme to a class name to apply on `<html>`.
 * "system" reads `prefers-color-scheme`. Falls back to "dark".
 */
export function resolveThemeClass(theme: Theme | null | undefined): "dark" | "light" {
  if (theme === "light") return "light";
  if (theme === "dark") return "dark";
  if (theme === "system") {
    if (typeof window !== "undefined" && window.matchMedia) {
      return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    }
    return "dark";
  }
  return "dark";
}

/**
 * Apply the theme class to `<html>`. Idempotent. Safe to call from
 * app boot before React mounts.
 */
export function applyThemeClass(theme: Theme | null | undefined): void {
  if (typeof document === "undefined") return;
  const cls = resolveThemeClass(theme);
  document.documentElement.classList.remove("dark", "light");
  document.documentElement.classList.add(cls);
}
