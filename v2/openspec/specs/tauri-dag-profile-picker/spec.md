# tauri-dag-profile-picker Specification

## Purpose
The per-step profile picker in the DAG editor.

## Requirements

### Requirement: ProfilePicker renders a dropdown

`ProfilePicker` MUST render a dropdown of available profile names.
Selecting a profile MUST call `onChange(profileName)`.

#### Scenario: selecting a profile fires the callback
- **WHEN** the user selects a profile from the dropdown
- **THEN** the onChange callback fires with the new profile name as its argument.

### Requirement: StepNode embeds a ProfilePicker

Each StepNode in PlanCanvas MUST embed a ProfilePicker that drives
the step's profiles[].

#### Scenario: step node shows selected profile
- **WHEN** the step has profiles=["example-coder"]
- **THEN** the node's picker shows "example-coder" as the selected value.
