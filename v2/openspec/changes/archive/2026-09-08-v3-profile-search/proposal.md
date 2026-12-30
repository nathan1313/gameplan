# Proposal: v3-profile-search

## Why

`/profiles` lists every profile in `~/.gameplan/profiles/*.yaml`
in alphabetical order. As that directory grows past ~15 entries
(a single project can have 8+ profiles across multiple repos
profiles, we're at 20+), the picker becomes unscanable. The
operator has to know the name they're looking for; fuzzy search
is the standard fix.

## What Changes

Add a search input above the profile list that filters profiles
by case-insensitive substring match against `name`, `display_name`,
and (loosely) the model id. Keyboard-friendly: focus on `/`,
clear on Esc, arrow keys move selection. Empty query shows all
profiles unchanged. No backend change — the list is already
loaded in memory; the search runs in React.

## Capabilities

- (existing) `tauri-profile-editor` — no spec change. The route
  layout gains a search input; the editor on the right is
  unchanged.

## Impact

- Single-file: `v2/src/routes/Profiles.tsx`. 60-80 lines added.
- No new dependencies.
- 5-8 new vitest cases for the filter logic.

## Out of scope

- Fuzzy matching (fzf-style) — substring is enough for v1.
- Multi-tag filtering — the operator can add tags to profile
  names themselves if they want grouping.
- Search across system_prompt / prompt_template content — those
  can be long and noisy.
