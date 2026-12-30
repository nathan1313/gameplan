# Proposal: v2-tauri-profile-commands

## Why

The /profiles surface shipped its React half (#47) against loader
stubs: the Rust `list_profiles` / `write_profile` commands were never
implemented, so in the real app the profile list silently falls back
to hardcoded sample data and the Save button's `invoke` throws. The
profile editor is the last surface that doesn't touch real data.

## What Changes

- New Rust commands `list_profiles` and `write_profile` in
  `commands.rs`, registered in `main.rs`.
- Profiles resolve from `GAMEPLAN_PROFILES_DIR` (env override for
  tests) else `$HOME/.gameplan/profiles/` — same directory the v1
  CLI reads, so UI edits are immediately live for `gameplan run`.
- YAML shape mapping: on-disk profiles nest the model
  (`model: {provider, id, base_url}`); the TS `Profile` interface is
  flat (`model_provider` / `model_id` / `base_url`). Rust maps
  nested → flat on read.
- `write_profile` round-trips: it loads the existing YAML document,
  updates ONLY `system_prompt` and `prompt_template` (the two fields
  the editor makes editable), and writes the document back —
  `parameters`, `hermes_profile`, key order, and any future fields
  survive untouched.
- TypeScript loader unification (#54): `profileLoader.ts` (names
  only, used by ProfilePicker) is deleted; `profilesLoader.ts` gains
  `listProfileNames()` derived from the single `list_profiles`
  payload.

## Capabilities

- `tauri-profile-commands` (new): profile read/list/write over the
  v1 profiles directory.

## Impact

- `v2/src-tauri/src/commands.rs`, `v2/src-tauri/src/main.rs`,
  `v2/src-tauri/Cargo.toml` (adds `serde_yaml`).
- `v2/src/lib/profilesLoader.ts`, deleted `v2/src/lib/profileLoader.ts`,
  `v2/src/components/ProfilePicker.tsx` import, associated tests.

Closes #53, closes #54.
