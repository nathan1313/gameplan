## Purpose

Capability covering `gameplan doctor`'s self-diagnostic checks. This
change adds a step-registry check that diffs the filesystem against
the live registry, surfacing step files that exist on disk but are
not registered with the `@step` decorator (because they were never
imported into `src/gameplan/steps/__init__.py`).

## ADDED Requirements

### Requirement: Step registry discovery

The system MUST walk `src/gameplan/steps/*.py` (excluding
`__init__.py`), parse each file for the class-level
`name = "..."` attribute, and produce a set of declared step names.

#### Scenario: Single-name discovery
- **WHEN** `src/gameplan/steps/do_notify.py` defines `class DoNotifyStep` with `name = "do_notify"`
- **THEN** the discovery function returns `{"do_notify"}` (plus the names from all other step files)

#### Scenario: Multi-class file discovery
- **WHEN** `src/gameplan/steps/do_store_artifact.py` defines two classes, one with `name = "do_store_artifact"` and another with `name = "do_fetch_artifact"`
- **THEN** the discovery function returns both names in the same set

#### Scenario: __init__.py excluded
- **WHEN** `src/gameplan/steps/__init__.py` exists alongside the step files
- **THEN** the discovery function ignores it (it contains only imports, no `@step` declarations)

#### Scenario: Malformed file skipped silently
- **WHEN** a step file has a syntax error or no recognizable `name = "..."` line
- **THEN** the discovery function continues with the remaining files and does not raise

### Requirement: Doctor surfaces unregistered step files

The system MUST add a "Step registry" section to `gameplan doctor`
that compares the discovered names against `all_step_names()` and
reports RED when any declared step is not registered.

#### Scenario: All steps registered → GREEN
- **WHEN** every step file's declared name appears in `all_step_names()`
- **THEN** `gameplan doctor` prints `  OK    N step type(s) registered` for the section, where N matches `len(all_step_names())`

#### Scenario: Unregistered step file → RED
- **WHEN** `src/gameplan/steps/do_notify.py` declares `name = "do_notify"` but `do_notify` is not in `all_step_names()`
- **THEN** `gameplan doctor` prints `  RED   <count> step file(s) not registered: <comma-separated names> — add to src/gameplan/steps/__init__.py` and the overall exit code is 1

#### Scenario: Empty registry → YELLOW
- **WHEN** `all_step_names()` returns an empty list
- **THEN** `gameplan doctor` prints `  YELLOW 0 step type(s) registered — check that src/gameplan/steps/__init__.py imports all step modules` (informational; covers a hypothetical fresh install with broken `__init__.py`)

### Requirement: Existing doctor checks unchanged

The change MUST NOT modify any existing doctor section (Installation,
Secrets, DB, Plans dir, Profiles dir, Locks, Migrations, Vendored
OpenSpec bin). All existing `tests/test_doctor.py` cases keep
passing.

#### Scenario: pytest baseline preserved
- **WHEN** `pytest tests/test_doctor.py` is run on the post-change tree
- **THEN** the test count is `>=` the pre-change count and no
  existing test fails. New tests cover the GREEN / RED / YELLOW
  step-registry states.

### Requirement: Discovery is fast

The step-registry discovery MUST complete in under 100ms on the
operator's machine. The check is invoked on every `gameplan doctor`
run, so it must not introduce noticeable latency.

#### Scenario: Discovery latency
- **WHEN** `gameplan doctor` runs on a tree with 30 step files
- **THEN** the total wall-clock time of the step-registry section is under 100ms (measured via `time.monotonic()` before/after the discovery call)

### Requirement: Fix command in the RED line

The RED message MUST include the exact file path and a one-line fix
hint, so the operator doesn't have to look up the import location.

#### Scenario: RED message includes fix
- **WHEN** the doctor prints a RED for missing step registration
- **THEN** the message contains the substring "add to src/gameplan/steps/__init__.py"
