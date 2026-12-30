# tauri-openspec-wizard Specification

## Purpose
The per-change editor for the openspec workflow UI: how the operator
walks a change through its four artifacts to completion.

## Requirements

### Requirement: Wizard routes to the change's artifact editor

`/openspec/editor/:changeName` MUST mount a wizard for the named
change. If `openspec_status` indicates the change does not exist,
the wizard MUST render a "change not found" message with a link back
to /openspec.

#### Scenario: Existing change

- **WHEN** the operator navigates to /openspec/editor/v3-foo and
  `openspec_status("v3-foo")` returns a ChangeStatus
- **THEN** the wizard renders with the sidebar + editor + Validate /
  Archive controls

#### Scenario: Missing change

- **WHEN** `openspec_status("ghost")` returns an error
- **THEN** the wizard renders "Change 'ghost' not found." with a link
  to /openspec and no editor

### Requirement: Sidebar reflects openspec artifact status

The wizard's sidebar MUST list all artifacts returned by
`openspec_status(...).artifacts`, in the order the schema defines
(proposal → specs → design → tasks for spec-driven). Each artifact
MUST show its `status` (done / ready / blocked) with a visual
indicator.

#### Scenario: New change with all artifacts blocked

- **WHEN** the change has only proposal:done and the rest blocked
- **THEN** the sidebar shows proposal as ✓, specs/design/tasks as ×

#### Scenario: Clicking a blocked artifact

- **WHEN** the operator clicks a × artifact
- **THEN** the editor pane shows a placeholder: "Waiting on
  <missing deps>" and the Save/Validate controls are hidden for
  that pane (still available for done/ready artifacts)

### Requirement: Editor panes map to artifacts

Each artifact pane MUST render the artifact body in an editor and
provide Save + Reset controls. The proposal and design panes use a
plain textarea. The specs pane is structured (see Spec editor
requirement). The tasks pane is a checkbox list (see Tasks editor
requirement).

#### Scenario: proposal pane

- **WHEN** the operator selects proposal
- **THEN** the wizard shows a textarea pre-filled with the
  contents of `<change>/proposal.md` (or empty if not yet written)
  and a Save button. Saving calls `openspec_write_artifact` with the
  contents and shows "Saved".

#### Scenario: design pane

- **WHEN** the operator selects design
- **THEN** same UX as proposal, on `<change>/design.md`

### Requirement: Specs pane edits capabilities as structured deltas

The specs pane MUST render the markdown of `specs/<cap>/spec.md` as
a structured editor with one capability (the file's name minus
`/spec.md`) and a list of requirement sections (## ADDED, ##
MODIFIED, ## REMOVED). Each requirement has a name, body, and a list
of WHEN/THEN scenarios. Editing in the structured pane writes back
the canonical markdown on Save.

#### Scenario: Specs pane with one ADDED requirement

- **WHEN** `specs/tauri-foo/spec.md` has one ### Requirement: bar with
  one #### Scenario: baz
- **THEN** the editor renders bar (editable name), bar's body, and
  baz's WHEN/THEN rows. The rendered markdown round-trips through
  Save without changes

#### Scenario: Add a new requirement

- **WHEN** the operator clicks "Add requirement" in the ADDED section
- **THEN** a new empty Requirement row appears and the canonical
  markdown gains a new ### Requirement block on Save

### Requirement: Tasks pane edits the checkbox list

The tasks pane MUST parse `tasks.md` as a list of `- [ ] X.Y
description` / `- [x] X.Y` rows and render each as a checkbox +
editable label. Saving writes the canonical markdown.

#### Scenario: Toggle a task

- **WHEN** the operator toggles task 1.1 to checked
- **THEN** the markdown gains `- [x] 1.1 ...` on Save

### Requirement: Auto-save per artifact

Each artifact editor MUST debounce-save on blur or after 500ms of
idle (whichever comes first). After save, the wizard MUST display
"Saved <relative time>". On failure, an inline error replaces the
status.

#### Scenario: Save success

- **WHEN** the operator edits and blurs the proposal textarea
- **THEN** within 500ms `openspec_write_artifact` is called and the
  status reads "Saved just now"

#### Scenario: Save failure

- **WHEN** the save returns Err (e.g. disk full, permission)
- **THEN** the inline status reads the error message verbatim

### Requirement: Validate runs openspec_validate

The Validate button MUST call `openspec_validate(changeName)` and
render the result. Errors appear inline by file (e.g.
`proposal.md: missing '## Why'`). Warnings appear in a collapsible.

#### Scenario: Validation success

- **WHEN** Validate is clicked and openspec_validate returns
  `{ valid: true, ... }`
- **THEN** a green "All checks passed" badge appears next to the
  Validate button

#### Scenario: Validation failure

- **WHEN** Validate returns one or more errors
- **THEN** the wizard renders them as a bulleted list grouped by
  file, with the offending path/line where available

### Requirement: Archive is gated by isPlanningComplete

The Archive button MUST be disabled when
`openspec_status(...).isPlanningComplete` is false. When clicked and
enabled, the wizard MUST show a confirm dialog ("Archive <name>?")
and on confirm call `openspec_archive`. On success navigate to
/openspec.

#### Scenario: Disabled until ready

- **WHEN** any artifact is blocked
- **THEN** the Archive button is disabled with a tooltip "Complete
  all artifacts first"

#### Scenario: Archive success

- **WHEN** all artifacts are done and the operator confirms
- **THEN** `openspec_archive` runs and on success the React app
  navigates to /openspec
