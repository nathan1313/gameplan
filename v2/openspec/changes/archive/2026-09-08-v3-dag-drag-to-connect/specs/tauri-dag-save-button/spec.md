## ADDED Requirements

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
