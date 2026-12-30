# tauri-profile-editor Specification

## Purpose
The profile editor: lists profiles from `~/.gameplan/profiles/*.yaml`,
shows the system_prompt + prompt_template fields editable, persists
via saveProfile.

## Requirements

### Requirement: /profiles lists profiles

The /profiles page MUST render a list of profiles via
profilesLoader.listProfiles().

#### Scenario: empty state
- **WHEN** the loader returns []
- **THEN** the page shows "(no profiles)".

#### Scenario: list of profiles
- **WHEN** the loader returns [{ name: "example-coder", system_prompt: "...", prompt_template: "..." }]
- **THEN** the page renders a selectable list with names.

### Requirement: selecting a profile opens the editor

Selecting a profile MUST load it via getProfile(name) and render
the system_prompt + prompt_template fields in textareas.

#### Scenario: editor shows the selected profile's content
- **WHEN** the operator selects "example-coder"
- **THEN** the textareas show the loaded system_prompt and prompt_template.

### Requirement: Save persists

The Save button MUST call profilesLoader.saveProfile(name, profile)
on click.

#### Scenario: save success
- **WHEN** the operator edits the prompt and clicks Save
- **THEN** saveProfile is called with the new content.

### Requirement: Model picker sourced from hermes's catalog

The profile editor MUST provide a model picker with two coupled
dropdowns: provider and model. The provider list MUST be the keys
of `~/.hermes/models_dev_cache.json`; the model list MUST be the
keys of `models_dev_cache[<provider>].models`. Picking a provider
filters the model dropdown. Picking a model sets
`profile.model_id`. The base_url field MUST auto-fill from
`models_dev_cache[<provider>].api` when a provider is selected
(the operator can still override the field manually).

#### Scenario: Operator selects a provider and model

- **WHEN** the operator opens the profile editor and picks
  provider "openrouter" and model "deepseek/deepseek-v4-flash-0731"
- **THEN** the profile's `model_provider` becomes "openrouter",
  `model_id` becomes "deepseek/deepseek-v4-flash-0731", and
  `base_url` is prefilled with the value from
  `models_dev_cache.openrouter.api`

#### Scenario: Provider has no models entry

- **WHEN** the operator picks a provider whose entry in
  models_dev_cache has no `models` key
- **THEN** the model dropdown shows a single "Type a model id"
  option and the operator can type freely

#### Scenario: Cache missing or unreadable

- **WHEN** `~/.hermes/models_dev_cache.json` does not exist or
  fails to parse
- **THEN** the picker shows "Cache unavailable" and the operator
  can type provider + model id by hand (no crash)

### Requirement: All Profile fields are editable

The editor MUST render input controls for every Profile field:
model_provider, model_id, base_url (optional, empty allowed),
budget_usd, system_prompt, prompt_template. None are read-only.

#### Scenario: Free-form edit

- **WHEN** the operator edits any field
- **THEN** the profile's local form state updates and a "Dirty"
  indicator appears; auto-save fires 500ms after the last keystroke

### Requirement: Auto-save with debounce + explicit Save

The editor MUST debounce-save on every keystroke after 500ms of
idle. An explicit Save button MUST also be available for immediate
save. Save status MUST render "Saved Ns ago" (or "error: ...") below
the editor. On success, the dirty indicator clears.

#### Scenario: Debounced auto-save

- **WHEN** the operator types in the system_prompt field
- **THEN** after 500ms of idle the save fires and the status
  reads "Saved just now"

#### Scenario: Explicit Save

- **WHEN** the operator clicks Save while dirty
- **THEN** the save fires immediately, dirty clears, and the
  status updates to "Saved just now"

#### Scenario: Save error

- **WHEN** the underlying writeProfile call returns Err
- **THEN** the status reads "error: <message>" and the dirty
  indicator stays on so the operator can retry

### Requirement: Inline validation on save

The editor MUST validate before each save and surface failures
inline. Failed validations: empty model_provider, empty model_id,
empty system_prompt, empty prompt_template, non-numeric budget_usd,
base_url present but not parseable as URL.

#### Scenario: Empty model_id

- **WHEN** the operator saves with model_id = ""
- **THEN** the save does NOT fire; an inline error reads
  "model_id is required" beneath the field

#### Scenario: Bad base_url

- **WHEN** the operator saves with base_url = "not-a-url"
- **THEN** the save does NOT fire; an inline error reads
  "base_url is not a valid URL"

### Requirement: Copy-to-new-profile

The editor header MUST show a "Copy" button. Clicking it calls
`copy_profile(<currentName>, <newName>)` with a default new name
of `<currentName>-copy`, then navigates to the new profile's
editor. If the destination already exists, an inline error reads
"profile <name> already exists".

#### Scenario: Copy fresh

- **WHEN** the operator clicks Copy on a profile "example-coder"
- **THEN** a new file `~/.gameplan/profiles/example-coder-copy.yaml`
  is written with the same content, and the editor navigates to
  the new profile

#### Scenario: Copy collision

- **WHEN** the operator clicks Copy but example-coder-copy already
  exists
- **THEN** the save does NOT fire; an inline error reads
  "profile example-coder-copy already exists"

### Requirement: Live preview panel

The editor MUST render a right-column preview panel that shows
the rendered prompt for a chosen issue. The panel has an input
field for "issue reference" (`<repo>#<number>`). When valid, the
panel fetches the issue body (via a new Tauri command that calls
`gh issue view`) and substitutes `{{state.repo}}`,
`{{state.issue_number}}`, `{{state.issue.title}}`,
`{{state.issue.body}}` into the current `prompt_template`. The
preview updates as the operator edits any field.

#### Scenario: Issue reference entered

- **WHEN** the operator types "example/project#596" and the gh
  fetch succeeds
- **THEN** the preview panel shows the rendered prompt with the
  issue's title, body, and repo substituted into the template

#### Scenario: gh fetch fails

- **WHEN** the issue reference is malformed or `gh` fails
- **THEN** the preview shows "preview unavailable" with the gh
  error; the editor pane is unaffected

#### Scenario: No reference entered

- **WHEN** the preview panel has an empty reference
- **THEN** the panel shows the raw template with `{{state.*}}`
  variables visible (so the operator sees what the template looks
  like before substitution)
