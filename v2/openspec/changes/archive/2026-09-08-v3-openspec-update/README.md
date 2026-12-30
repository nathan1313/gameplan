# v3-openspec-update

Update button on /openspec that bumps the vendored @fission-ai/openspec exact pin. Backend: new Tauri command openspec_update_to that runs pnpm add @fission-ai/openspec@<version> --save-exact in v2/, then returns the new current version. The dashboard already shows the badge; this change wires the button. Frontend: confirm dialog ('Update vendored openspec to 1.13.0?'), in-flight spinner, success reload, error inline. Caches no-op: pnpm is the source of truth.
