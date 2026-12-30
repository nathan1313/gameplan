## Purpose

The profile editor: lists profiles from `~/.gameplan/profiles/*.yaml`,
shows the system_prompt + prompt_template fields editable, persists
via saveProfile.

## ADDED Requirements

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
