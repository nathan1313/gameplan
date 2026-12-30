# hive-profiles spec delta

## ADDED Requirements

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

When a step's profile is a hive profile, the system MUST run every
worker concurrently against the step-rendered prompt (appending the
worker's role annotation), then run a single manager synthesis call
whose prompt contains the original prompt plus every worker output
labeled with role, profile name, and model.

#### Scenario: workers run concurrently and manager synthesizes

- **WHEN** a hive with two workers executes
- **THEN** both worker hermes calls complete before the manager
  call starts, each worker prompt contains its role annotation, and
  the manager prompt contains both worker outputs with role labels

#### Scenario: worker member system prompts are honored

- **WHEN** a worker executes
- **THEN** the worker's own profile system_prompt is used, and the
  manager call uses the hive profile's system_prompt with the
  manager member's model

#### Scenario: all workers failed skips the manager

- **WHEN** every worker returns an infra-failure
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
