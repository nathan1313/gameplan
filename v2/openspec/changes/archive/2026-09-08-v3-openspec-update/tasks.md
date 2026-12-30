# Tasks: v3-openspec-update

## 1. Backend

- [x] 1.1 Rust: openspec_update_to(version) — semver validate, run `pnpm add ... --save-exact` in v2, return new current version
- [x] 1.2 Rust tests: rejects invalid version; (optional) mock pnpm to test success path
- [x] 1.3 Register openspec_update_to in main.rs

## 2. Frontend

- [x] 2.1 v2/src/lib/openspec.ts: add `updateTo(version)` wrapper
- [x] 2.2 OpenSpec.tsx: enable Update button; confirm dialog; reload on success

## 3. Tests

- [x] 3.1 Frontend test: Update button disabled when versions match; enabled when differ
- [x] 3.2 Frontend test: clicking Update + confirm calls openspec_update_to and reloads on success
- [x] 3.3 Frontend test: clicking Update + confirm shows inline error on failure

## 4. Verify

- [x] 4.1 pnpm vitest run green
- [x] 4.2 cargo test green
- [x] 4.3 pnpm build green
- [x] 4.4 openspec validate v3-openspec-update clean
