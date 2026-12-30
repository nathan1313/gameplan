# tauri-dag-save-button Specification

## Purpose
The Save button on the editor toolbar.

## Requirements

### Requirement: Save button enabled when dirty

The Save button MUST be enabled iff the in-memory Plan differs
from the loaded Plan (deep-equal comparison).

#### Scenario: clean state -> disabled
- **WHEN** the in-memory Plan is deep-equal to the loaded Plan
- **THEN** the Save button is disabled.

#### Scenario: dirty state -> enabled
- **WHEN** a step's profiles[] has been edited (mismatch)
- **THEN** the Save button is enabled.

### Requirement: Save persists via planLoader

Clicking Save MUST call planLoader.savePlan(name, plan) and
clear the dirty flag on success.

#### Scenario: save success -> dirty cleared
- **WHEN** the user clicks Save and planLoader.savePlan resolves
- **THEN** the dirty flag is cleared and a "Saved" message is shown.

#### Scenario: save error -> dirty stays + error shown
- **WHEN** the user clicks Save and planLoader.savePlan rejects
- **THEN** the dirty flag stays set and an error message is shown.

### Requirement: save_plan merges unknown top-level keys

The Tauri save_plan command MUST read the existing plan file,
parse it as YAML, and merge the new steps/edges into the existing
top-level structure. Any top-level keys not present in the
incoming Plan (e.g. `version: 2`, `author: foo`, `notes: ...`)
MUST be preserved in the written file.

#### Scenario: save_plan preserves an unknown key
- **WHEN** the existing plan YAML has a `version: 2` top-level key and the new Plan has only `name`/`description`/`steps`/`edges`
- **THEN** the file written by save_plan still contains `version: 2` alongside the new steps/edges.

#### Scenario: save_plan on a non-existent file writes a fresh file
- **WHEN** the plan file does not exist
- **THEN** save_plan creates a new file containing only the new Plan's keys.
