## Purpose

The Save button on the editor toolbar.

## ADDED Requirements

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
