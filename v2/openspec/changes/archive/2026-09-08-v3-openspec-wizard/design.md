# Design: v3-openspec-wizard

## Context

The wizard is the longest-lived surface in this app: the operator
opens it, edits for hours/days, archives. Most of the work is text
editing against markdown files that openspec's parser is the source
of truth for. Two consequences:

1. Round-trip fidelity matters. Saving through a fancy editor
   that rewrites the markdown in unexpected ways would silently break
   the validator.
2. The structured editors (Specs, Tasks) need to parse and emit the
   SAME markdown that openspec reads, not a richer format.

## Goals

- The wizard edits real openspec files exactly as openspec expects.
- Each artifact has its own editor and auto-save; one artifact's
  failure never blocks the others.
- Status updates without polling (one fetch on mount, one on
  every save, one on Validate/Archive success).

## Decisions

- **Plain markdown for proposal/design, structured for specs/tasks.**
  Proposal and design are free-form prose — a textarea is right.
  Specs and tasks have a constrained shape (capability → deltas,
  tasks → checkbox list); structured editors prevent drift and
  surface missing scenarios inline. Both serialize back to the
  canonical markdown the validator parses.
- **SpecEditor re-parses on every keystroke** but writes on blur
  (or 500ms idle). Parsing the same markdown we save keeps the
  render and emit code symmetric — if we change parsing, we change
  emitting together.
- **Auto-save debounce per artifact** (500ms idle). The 500ms window
  is short enough that a normal "tab away and check my work" feels
  instant but long enough to batch keystrokes inside a single
  requirement body.
- **The capability name is derived from the file path**:
  `specs/<cap>/spec.md` → capability `<cap>`. We don't expose a
  rename — the operator can move the file in their terminal.
- **No in-browser diff viewer.** "Archive" moves the change to
  `openspec/changes/archive/<date>-<name>/`; the operator can `git
  diff` if they want a review before merging the spec changes
  into `openspec/specs/<cap>/spec.md`.

## Risks

- Round-tripping complex markdown (code blocks, tables) is the
  classic regression source. The SpecEditor only emits canonical
  headings (`## ADDED Requirements` / `### Requirement: <name>` /
  `#### Scenario: <name>`) and their bodies — no attempts to
  preserve unknown sections. Out-of-spec markdown gets stripped.
  Acceptable: a change that introduces non-canonical sections
  shouldn't go through the GUI.
- The wizard can't yet show the diff between the current spec and
  what archive will write. Defer; the v1 CLI's `openspec archive`
  already prints the changed-specs list.
