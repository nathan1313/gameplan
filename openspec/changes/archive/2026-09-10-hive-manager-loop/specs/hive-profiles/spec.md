# hive-profiles spec delta

## MODIFIED Requirements

### Requirement: Parallel worker execution with manager synthesis

When a step's profile is a hive profile, the system MUST run a
manager-driven loop. Round 0 runs every worker concurrently against
the step-rendered prompt with role annotations. In rounds 1 through
`hive.max_rounds` (default 6), the manager — one persistent hermes
session — reviews the running transcript and either delegates to
named workers (one or more `DELEGATE:`/`TASK:` blocks, executed in
parallel against the workers' own persistent sessions) or finalizes
(a `FINAL:` block). A manager output with no directives MUST be
treated as a FINAL answer.

#### Scenario: workers run concurrently and manager synthesizes

- **WHEN** a hive with two workers executes
- **THEN** both worker hermes calls complete before the first
  manager turn starts, each worker prompt contains its role
  annotation, and the manager's turn-1 prompt contains both worker
  outputs with role labels

#### Scenario: manager re-delegates with feedback

- **WHEN** round 0 completes and the manager's turn emits
  `DELEGATE: worker-a` with `TASK:` instructions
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

- **WHEN** every round-0 worker returns an infra-failure
- **THEN** no manager call is made and the hive result is an
  infra-failure

#### Scenario: nested hive is rejected

- **WHEN** a hive's manager or worker name resolves to a profile
  that is itself a hive
- **THEN** the hive result is an infra-failure identifying the
  nested member

## ADDED Requirements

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
