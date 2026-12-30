# Proposal: v3-profile-editor-interactive

## Why

ProfileEditor.tsx currently renders model_provider / model_id /
base_url / budget_usd as a read-only string. Operators have to
edit the YAML in their terminal to change models — defeats the
purpose of having a GUI. The system_prompt / prompt_template
fields are editable but only fire Save on explicit click; there's
no model picker, no auto-save, no live preview of the rendered
template.

## What Changes

- All six Profile fields editable: model_provider, model_id,
  base_url, budget_usd, system_prompt, prompt_template.
- Model picker: a provider dropdown sourced from
  `~/.hermes/models_dev_cache.json` (hermes's own model catalog).
  Picking a provider filters the model dropdown to that provider's
  models. base_url pre-fills from the provider's `api` field.
- Auto-save: 500ms debounce after the last keystroke on any
  field. Explicit Save button remains for instant save.
- Inline validation: model_id / system_prompt non-empty, base_url
  parses as URL, budget_usd non-negative number. Status text shows
  errors and "Saved Ns ago".
- Copy-to-new-profile: button in the header forks the current
  profile to `<current-name>-copy.yaml` and navigates to the new
  profile's editor. The Rust side's write_profile refuses to
  create (already validated), so the copy logic is: read current
  body, swap the `name` field, write to the new path. New
  Tauri command `copy_profile(src, dst)` does this atomically.
- Live preview panel: right column, parallel to the editor.
  Inputs: an issue number (typed into a search field, e.g.
  `example/project#596`). The loader fetches the issue body via
  the existing `getStatus` infrastructure (or a new
  `openspec_fetch_issue`). The preview renders the prompt_template
  with `{{state.repo}}`, `{{state.issue_number}}`,
  `{{state.issue.body}}` substituted. Renders live as the operator
  types.

## Capabilities

- `tauri-profile-editor` (new): the new Tauri commands +
  Rust-side `models_dev_cache` reader + the React editor.

## Impact

- `v2/src-tauri/src/commands.rs`: extend Profile struct to include
  `budget_usd` (currently unmodeled by the UI), add
  `list_hemes_models()` and `copy_profile()` Tauri commands.
- `v2/src/lib/profilesLoader.ts`: add `listHermesModels()` and
  `copyProfile()` wrappers, expand Profile interface.
- `v2/src/lib/profileTemplate.ts`: tiny render function that
  substitutes `{{state.*}}` variables.
- `v2/src/components/ProfileEditor.tsx`: full rewrite to support
  the picker, auto-save, validation, copy, and preview panel.
- `v2/src/components/ModelPicker.tsx`: provider + model dropdowns.
- `v2/src/components/PromptPreview.tsx`: live-render panel.

Closes #64.
