# Design: v3-profile-editor-interactive

## Context

The current ProfileEditor is a textarea-pair. We need a model
picker (a coupled provider+model dropdown sourced from hermes's
own catalog), a six-field editable form, debounced auto-save,
inline validation, a copy-to-new button, and a live preview
panel. Each piece is small; the work is wiring them coherently.

## Goals

- The picker is the centerpiece: pick provider, get a model list,
  pick model, get model_id + base_url auto-filled.
- All edits are persisted, every keystroke, after a brief debounce.
- The live preview is a one-glance read of "what would hermes
  actually run if I pressed Save right now" — not a fancy diff.

## Decisions

- **Source of truth for the picker: hermes's own cache**
  (`~/.hermes/models_dev_cache.json`). A new Rust command
  `list_hemes_models()` reads this file on demand. No PATH lookup
  of hermes needed — the cache is plain JSON.
- **Picker is a one-way sync**: provider select → model list
  derived from cache; model select → model_id set + (if user
  hasn't manually overridden) base_url from cache. base_url stays
  an editable field for the "custom OpenAI-compatible endpoint"
  case.
- **Preview uses `gh issue view` over a new Tauri command**
  `fetch_issue_gh(repo, number)` — same pattern as
  `openspec_list_open_issues` already in the Rust bridge.
  `gh` is on PATH in dev and in the same opener bundle the
  packaged app already uses; if the spawn fails, the preview
  shows "unavailable" with the error.
- **Validation lives in `profileTemplate.ts` (or a sibling)** so
  the same rules apply to programmatic saves and UI saves.
- **Auto-save debounce is 500ms** (same as the openspec editors).
- **Copy-to-new uses an atomic Rust command** that reads the
  source YAML, rewrites the name field, writes to the new path.
  Mirrors write_profile's "refuse to create" rule in the
  destination guard.
- **Profile interface is expanded** to include all six fields
  (budget_usd is currently in the YAML but the TS interface
  drops it — fix that as part of this change).

## Risks

- The hermes cache may list providers the operator has no API
  key for. The picker doesn't gate by env presence — that's the
  responsibility of gameplan's own model_routing rules. The
  picker is descriptive, not authoritative.
- Live preview requires network for `gh issue view`. If the
  operator is offline, the panel degrades gracefully; it never
  blocks editing.
