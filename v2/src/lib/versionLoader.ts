/**
 * Loader for the #154 GUI footer version string.
 *
 * Calls the `app_version` Tauri command. Falls back to
 * `__GAMEPLAN_FALLBACK_VERSION__` (replaced at build time by Vite
 * with the pyproject.toml version) when running outside Tauri
 * (e.g. `pnpm test` in jsdom, or `vite dev` in a plain browser).
 */
declare const __GAMEPLAN_FALLBACK_VERSION__: string | undefined;

type TauriInvoke = (
  cmd: string,
  args?: Record<string, unknown>,
) => Promise<unknown>;

const FALLBACK_VERSION =
  (typeof __GAMEPLAN_FALLBACK_VERSION__ !== "undefined"
    ? __GAMEPLAN_FALLBACK_VERSION__
    : "0.0.0-dev");

/** Returns the gameplan version string for the footer. */
export async function appVersion(): Promise<string> {
  if (typeof window !== "undefined") {
    const tauri = (window as unknown as {
      __TAURI_INTERNALS__?: { invoke?: TauriInvoke };
    }).__TAURI_INTERNALS__;
    if (tauri?.invoke) {
      try {
        const v = (await tauri.invoke("app_version")) as string | null;
        if (v && v !== "unknown") return v;
      } catch {
        /* fall through to fallback */
      }
    }
  }
  return FALLBACK_VERSION;
}
