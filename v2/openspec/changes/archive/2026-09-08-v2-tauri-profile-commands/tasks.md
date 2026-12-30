# Tasks: v2-tauri-profile-commands

## 1. Rust commands

- [x] 1.1 Add serde_yaml to Cargo.toml
- [x] 1.2 profiles_dir() helper (GAMEPLAN_PROFILES_DIR env, else ~/.gameplan/profiles)
- [x] 1.3 Profile struct (flat, Serialize/Deserialize) + name validation shared with plan commands
- [x] 1.4 list_profiles: read *.yaml, map nested->flat, skip unparseable, sort by name
- [x] 1.5 write_profile: Value-document edit of system_prompt + prompt_template only; error when file missing; refuse create
- [x] 1.6 Register both commands in main.rs

## 2. Rust tests (GAMEPLAN_PROFILES_DIR tmp dirs, ENV_LOCK serialized)

- [x] 2.1 list_profiles returns flat-mapped profiles sorted by name
- [x] 2.2 list_profiles skips a malformed yaml, returns the rest
- [x] 2.3 list_profiles empty when dir missing/empty
- [x] 2.4 write_profile updates the two prompt fields and preserves parameters + hermes_profile
- [x] 2.5 write_profile errors on missing profile, creates nothing
- [x] 2.6 both commands reject "../traversal" and empty names

## 3. TypeScript unification (#54)

- [x] 3.1 profilesLoader.ts: add listProfileNames() derived from listProfiles()
- [x] 3.2 Delete profileLoader.ts; repoint ProfilePicker import at profilesLoader
- [x] 3.3 Update tests that mock ../lib/profileLoader

## 4. Verify

- [x] 4.1 cargo test green
- [x] 4.2 pnpm vitest run green
- [x] 4.3 pnpm build green
