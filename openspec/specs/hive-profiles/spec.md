# hive-profiles Specification

## Purpose
TBD - created by archiving change hive-profiles. Update Purpose after archive.

## Requirements

### Requirement: Hive profile schema

A profile YAML MAY carry a `hive:` block with a `manager` profile
name and a `workers` list of `{profile, role}` entries. When
`hive:` is present, the `workers` list MUST be non-empty and the
`model:` block is NOT required; `system_prompt` and
`prompt_template` remain required (the manager output contract and
step task framing live there).

#### Scenario: valid hive profile loads

- **WHEN** a profile YAML has `hive.manager` and two
  `hive.workers` entries with profile names and roles
- **THEN** Profile.from_yaml parses the block into
  `profile.hive.manager` and `profile.hive.workers`, and
  `validate()` returns no errors even without a `model:` block

#### Scenario: hive without workers is invalid

- **WHEN** a profile YAML has `hive.manager` but an empty or
  missing `workers` list
- **THEN** `validate()` reports that a hive requires at least one
  worker

#### Scenario: hive block round-trips

- **WHEN** a profile with a `hive:` block is serialized with
  to_yaml and re-parsed with from_yaml
- **THEN** the manager and every worker (profile + role) survive
  the round trip

### Requirement: Parallel worker execution with manager synthesis

When a step's profile is a hive profile, the system MUST run a
manager-driven loop in which NOTHING executes unless the manager
delegates it. The manager's first turn receives the step prompt and
the worker roster; in each of up to `hive.max_rounds` (default 6)
rounds it either delegates (`DELEGATE:`/`TASK:` blocks, parallel
execution against the named workers' persistent sessions) or
finalizes (`FINAL:`). A worker that is never delegated MUST NOT
run — an unneeded worker costs zero. A manager output with no
directives MUST be treated as a FINAL answer. Every worker
invocation MUST carry the worker's role annotation.

#### Scenario: manager skips an unneeded worker

- **WHEN** the hive has a researcher worker and the manager
  finalizes without ever delegating to it
- **THEN** the researcher worker is never invoked and its cost is
  zero

#### Scenario: manager fires a worker mid-loop

- **WHEN** an implementation worker's output raises a question and
  the manager's next turn delegates to the researcher for the
  first time
- **THEN** the researcher runs in that round with its role
  annotation and the manager's instructions, and its output appears
  in the following manager turn

#### Scenario: workers run concurrently and manager synthesizes

- **WHEN** the manager delegates to two workers in one turn
- **THEN** both workers run concurrently, and the manager's
  following turn sees both outputs with role labels

#### Scenario: manager re-delegates with feedback

- **WHEN** the manager's turn emits `DELEGATE: worker-a` with
  `TASK:` instructions after worker-a already ran
- **THEN** worker-a runs again with its prior session resumed, the
  instructions appended, and the manager's next turn sees the new
  output in the transcript

#### Scenario: parallel delegations in one turn

- **WHEN** one manager turn emits two DELEGATE blocks naming
  different workers
- **THEN** both workers run, and both outputs appear in the
  transcript of the following manager turn

#### Scenario: final answer ends the loop

- **WHEN** a manager turn contains a `FINAL:` block
- **THEN** no further worker or manager calls are made and the
  hive result's outcome, branch, and session id come from that turn

#### Scenario: parse-miss finalizes instead of erroring

- **WHEN** a manager turn contains neither DELEGATE nor FINAL
  markers
- **THEN** the entire output is treated as the FINAL answer and the
  loop ends normally

#### Scenario: round cap forces synthesis

- **WHEN** the manager has delegated for max_rounds rounds without
  a FINAL
- **THEN** one forced manager turn instructs immediate synthesis
  and its output becomes the result

#### Scenario: worker member system prompts are honored

- **WHEN** a worker executes
- **THEN** the worker's own profile system_prompt is used, and the
  manager call uses the hive profile's system_prompt amended with
  the worker roster and the delegation protocol

#### Scenario: all workers failed skips the manager

- **WHEN** every worker profile in the hive fails to load at hive
  start (missing or nested-hive members)
- **THEN** no manager call is made and the hive result is an
  infra-failure

#### Scenario: nested hive is rejected

- **WHEN** a hive's manager or worker name resolves to a profile
  that is itself a hive
- **THEN** the hive result is an infra-failure identifying the
  nested member

### Requirement: Hive result aggregation

The hive result MUST expose the manager's outcome, branch, and
session id; MUST sum member costs into cost_usd; and MUST append
worker transcripts to raw_output so worker output survives run
cleanup.

#### Scenario: costs sum

- **WHEN** two workers and a manager each report a cost
- **THEN** the hive result cost_usd equals the sum of all three

#### Scenario: worker transcripts survive

- **WHEN** the hive completes
- **THEN** the result raw_output contains every worker's raw output
  under a worker-transcripts appendix, labeled by role

### Requirement: Hive authoring in the profile editor

The v2 profile editor MUST allow enabling hive mode on a profile,
choosing a manager from existing profile names, and adding/removing
worker rows with a profile picker and free-text role. In hive mode
the model picker MUST NOT be required. The hive block MUST
round-trip through list_profiles and write_profile without data
loss.

#### Scenario: hive block survives the GUI write path

- **WHEN** a hive profile is written via write_profile and read
  back via list_profiles
- **THEN** manager and every worker (profile + role) are preserved,
  and unrelated YAML keys are untouched

#### Scenario: hive mode relaxes model validation

- **WHEN** hive mode is enabled in the editor with a manager and at
  least one worker but no model selected
- **THEN** the profile saves without a model-required error

### Requirement: Session persistence across hive rounds

The system MUST keep one hermes session for the manager and one per
worker across the entire hive execution, resuming each on every
subsequent turn, so feedback references prior attempts.

#### Scenario: worker session resumes on re-delegation

- **WHEN** a worker is delegated to in round 0 and again in round 2
- **THEN** the round-2 invocation passes the round-0 session id to
  hermes via --resume

### Requirement: max_rounds configuration

A hive profile MAY set `hive.max_rounds` (integer >= 1). When
absent the loop cap MUST default to 6. The GUI hive section MUST
expose the field and round-trip it losslessly.

#### Scenario: default applied

- **WHEN** a hive profile has no max_rounds key
- **THEN** the effective loop cap is 6

#### Scenario: GUI round trip

- **WHEN** max_rounds is edited in the profile editor and the
  profile is re-read
- **THEN** the same integer is returned
