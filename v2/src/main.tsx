import React from "react";
import ReactDOM from "react-dom/client";
import { HashRouter } from "react-router-dom";
import App from "./App";
import "./index.css";
import { applyThemeClass, resolveThemeClass } from "./lib/theme";

// Apply the persisted theme before React mounts so the operator
// never sees a flash of the wrong palette (#140). We don't await
// `getGuiSettings` here — that would block first paint. Read the
// cached value from a `data-theme` attribute the Tauri-side could
// set on boot, or fall back to "dark" (the existing default) when
// running in browser preview mode.
try {
  const cached = document.documentElement.dataset.theme as
    | "dark"
    | "light"
    | "system"
    | undefined;
  applyThemeClass(cached ?? "dark");
} catch {
  applyThemeClass("dark");
}

// HashRouter, not BrowserRouter: Tauri production builds serve the
// frontend over a custom protocol with no SPA fallback, so a cold
// load or webview reload on a deep route (/openspec/editor/foo)
// would 404. Hash routing (#/openspec/editor/foo) always resolves
// to index.html. Route tests use MemoryRouter and are unaffected.
ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <HashRouter>
      <App />
    </HashRouter>
  </React.StrictMode>
);