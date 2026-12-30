# tauri-profile-commands Specification

## Purpose
How the v2 UI reads and edits v1 gameplan profiles on disk. Profiles
are YAML bundles (model + system prompt + prompt template + budget)
living in the same directory the v1 CLI reads, so an edit in the UI
is live for the next `gameplan run` with no sync step.

## Requirements

### Requirement: List profiles from the v1 profiles directory

The system MUST provide a `list_profiles` command that returns every
`*.yaml` profile in the profiles directory — `GAMEPLAN_PROFILES_DIR`
when set, otherwise `$HOME/.gameplan/profiles/` — mapped from the
on-disk nested YAML shape to the UI's flat Profile shape
(`model.provider` → `model_provider`, `model.id` → `model_id`,
`model.base_url` → `base_url`), sorted by name.

#### Scenario: UI opens /profiles against the operator's real directory

- **WHEN** `list_profiles` runs with `$HOME/.gameplan/profiles/`
  containing `example-coder.yaml` and `example-validator.yaml`
- **THEN** both profiles are returned with name, flattened model
  fields, system_prompt, prompt_template, and budget_usd populated

#### Scenario: A profile file fails to parse

- **WHEN** one `*.yaml` file in the directory is malformed
- **THEN** the command returns the remaining valid profiles and does
  not fail the whole list

### Requirement: Write profile preserves unedited fields

The system MUST provide a `write_profile` command that loads the
existing YAML document for the named profile, updates only
`system_prompt` and `prompt_template`, and writes the document back
with all other keys (including `parameters`, `hermes_profile`, and
key ordering) preserved.

#### Scenario: Operator edits the system prompt only

- **WHEN** `write_profile` saves a profile whose on-disk YAML has
  `parameters` and `hermes_profile` keys
- **THEN** after the write, those keys and their values are
  unchanged and only the two prompt fields differ

#### Scenario: Write targets a profile that does not exist

- **WHEN** `write_profile` is called with a name that has no
  corresponding `<name>.yaml` in the profiles directory
- **THEN** the command returns an error and creates no file

### Requirement: Profile name validation

Both commands MUST reject profile names that are empty or contain
`/` or `..` (path traversal), matching the plan-command validation.

#### Scenario: Traversal attempt

- **WHEN** either command receives the name `../secrets`
- **THEN** the command returns an error and touches no file outside
  the profiles directory

### Requirement: Single profile payload for all UI consumers

The UI MUST derive every profile list (full objects for the editor,
names for the DAG editor's profile picker) from the one
`list_profiles` command — no second loader with a divergent
hardcoded fallback list.

#### Scenario: Picker and editor show the same profiles

- **WHEN** the operator opens the DAG editor's profile picker and
  the /profiles page in the same session
- **THEN** both surfaces show the same set of profile names sourced
  from `list_profiles`
