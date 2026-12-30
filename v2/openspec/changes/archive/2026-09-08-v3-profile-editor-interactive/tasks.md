# Tasks: v3-profile-editor-interactive

## 1. Rust bridge

- [x] 1.1 Read /home/user/.hermes/models_dev_cache.json shape; confirm Rust model
- [x] 1.2 list_hemes_models(): read cache, return {providers: [{id, name, api, env, models: [{id, name, ...}]}]}
- [x] 1.3 copy_profile(src, dst): atomic read-rewrite-write
- [x] 1.4 fetch_issue_gh(repo, number): wraps `gh issue view --json`
- [x] 1.5 Expand Profile struct on the Rust side to include budget_usd
- [x] 1.6 Register new Tauri commands
- [x] 1.7 Rust tests for: cache missing (graceful), copy collision, fetch_issue_gh bad ref

## 2. TypeScript

- [x] 2.1 v2/src/lib/profilesLoader.ts: add listHermesModels, copyProfile, fetchIssueGh
- [x] 2.2 v2/src/lib/profileTemplate.ts: substitute {{state.*}} variables; validate
- [x] 2.3 v2/src/lib/profileTemplate.test.ts: render and validation round-trips

## 3. UI components

- [x] 3.1 v2/src/components/ModelPicker.tsx: provider + model dropdowns
- [x] 3.2 v2/src/components/PromptPreview.tsx: live render panel
- [x] 3.3 v2/src/components/ProfileEditor.tsx: full rewrite with picker, auto-save, validation, copy, preview

## 4. Tests

- [x] 4.1 ModelPicker tests: provider select filters model list; cache missing renders fallback
- [x] 4.2 ProfileEditor tests: edits fire debounced save, validation prevents save, copy button calls Tauri
- [x] 4.3 PromptPreview tests: empty ref shows raw template; valid ref shows substituted preview

## 5. Verify

- [x] 5.1 pnpm vitest run green
- [x] 5.2 cargo test green
- [x] 5.3 pnpm build green
- [x] 5.4 openspec validate v3-profile-editor-interactive clean
- [x] 5.5 Live E2E via computer_use: open a profile, change model via picker, save, verify file changed
