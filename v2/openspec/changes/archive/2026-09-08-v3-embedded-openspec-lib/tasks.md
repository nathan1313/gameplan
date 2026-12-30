# Tasks: v3-embedded-openspec-lib

## 1. Vendoring

- [ ] 1.1 Confirm `@fission-ai/openspec@1.12.0` exact pin in v2/package.json (pnpm add with --save-exact)
- [ ] 1.2 Confirm v2/node_modules/.bin/openspec exists and resolves
- [ ] 1.3 Smoke test the vendored CLI against v2/openspec/ (init-not-needed; v2 already has a root)

## 2. Rust bridge

- [ ] 2.1 resolve_openspec_bin() helper: OPENSPEC_BIN env override, then dev-mode <workspace>/v2/node_modules/.bin/openspec, then packaged resource dir
- [ ] 2.2 spawn_openspec(root, args) helper: stderr capture, OPENSPEC_TELEMETRY=0, project-root via -p flag (or chdir)
- [ ] 2.3 Tauri commands: openspec_list_changes, openspec_list_specs, openspec_status, openspec_new_change, openspec_read_artifact, openspec_write_artifact, openspec_validate, openspec_validate_all, openspec_archive, openspec_instructions, openspec_current_version, openspec_latest_version
- [ ] 2.4 Register all commands in main.rs

## 3. TypeScript loader

- [ ] 3.1 v2/src/lib/openspec.ts typed wrappers for every command (passthrough to invoke)
- [ ] 3.2 Unit tests in v2/src/lib/openspec.test.ts with mocked invoke

## 4. Rust tests

- [ ] 4.1 resolve_openspec_bin env override wins
- [ ] 4.2 spawn_openspec returns Err on non-zero exit with stderr captured
- [ ] 4.3 openspec_list_changes parses JSON shape and returns array
- [ ] 4.4 openspec_status returns ChangeStatus shape
- [ ] 4.5 openspec_current_version reads the vendored package.json
- [ ] 4.6 openspec_latest_version calls the registry and parses semver

## 5. Verify

- [ ] 5.1 cargo test green
- [ ] 5.2 pnpm vitest run green
- [ ] 5.3 pnpm build green
- [ ] 5.4 openspec validate v3-embedded-openspec-lib clean
