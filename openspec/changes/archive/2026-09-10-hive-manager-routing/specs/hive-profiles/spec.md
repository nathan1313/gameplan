# hive-profiles spec delta

## MODIFIED Requirements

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
