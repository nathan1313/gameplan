import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

// Read the gameplan version from the workspace pyproject.toml so
// the GUI footer has a meaningful string even outside Tauri (where
// the `app_version` command returns "unknown"). This file lives
// two levels up from v2/ (gameplan root → pyproject.toml).
const HERE = dirname(fileURLToPath(import.meta.url));
const PYPROJECT = resolve(HERE, "..", "pyproject.toml");

function readGameplanVersion(): string {
  try {
    const text = readFileSync(PYPROJECT, "utf8");
    const match = text.match(/^version\s*=\s*"([^"]+)"/m);
    return match ? match[1] : "0.0.0-dev";
  } catch {
    return "0.0.0-dev";
  }
}

// Vite config for the gameplan-ui Tauri webview bundle.
// Serves React + TypeScript from /src and emits to /dist.
// Tauri's Rust backend (src-tauri/) loads the dist/index.html on boot.
export default defineConfig({
  plugins: [react()],
  define: {
    __GAMEPLAN_FALLBACK_VERSION__: JSON.stringify(readGameplanVersion()),
  },
  server: { port: 1420, strictPort: true },
  build: { outDir: "dist", sourcemap: true },
  test: {
    environment: "jsdom",
    // Load @testing-library/jest-dom matchers per test run.
    setupFiles: ["./vitest.setup.ts"],
  },
});
