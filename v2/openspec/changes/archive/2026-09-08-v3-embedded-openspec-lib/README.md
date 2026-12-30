# v3-embedded-openspec-lib

Vendored @fission-ai/openspec exact-pinned in v2/package.json. The Tauri UI spawns the vendored bin (node_modules/.bin/openspec) — never the system openspec — so upgrades are deliberate, port is preserved, and the existing global install is untouched.
