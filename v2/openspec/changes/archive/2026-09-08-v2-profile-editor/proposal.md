## Why

Sub-ticket #47 (epic #12). The /profiles placeholder needs a real
editor. Per the epic body, "Profile editor (system prompt + prompt
template + parameters)."

For this commit: a stub `profilesLoader` (mirroring the pattern
used by `planLoader` and `issuesLoader`) + a real editor route.
The Tauri listProfiles/writeProfile Rust commands are a paired
sub-ticket not yet filed; the React side ships with hardcoded
sample profiles so the UI is testable + demonstrable.

## What Changes

- v2/src/lib/profilesLoader.ts: listProfiles() + getProfile(name) +
  saveProfile(name, profile). Stub fallbacks.
- v2/src/components/ProfileEditor.tsx: form with system_prompt +
  prompt_template textareas.
- v2/src/routes/Profiles.tsx: real list + editor (replaces the
  placeholder). Selecting a profile opens the editor. Save button
  persists via saveProfile.
- v2 Vitest tests for the editor.

## Capabilities

### New Capabilities
- `tauri-profile-editor`: the React-side profile editor. Stubbed
  for v2; real Tauri call when the Rust command ships.

## Impact

- v2/src/lib/profilesLoader.ts (new)
- v2/src/components/ProfileEditor.tsx (new)
- v2/src/routes/Profiles.tsx (rewrite)
- Tests: v2/src/components/ProfileEditor.test.tsx, v2/src/routes/Profiles.test.tsx
