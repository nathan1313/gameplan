# Design: hive profiles

## Schema

```yaml
name: example-coder-hive
hive:
  manager: example-coder        # profile name; its MODEL is used for synthesis
  workers:
    - profile: example-coder
      role: implementer
    - profile: example-coder-k3
      role: skeptic
system_prompt: |               # manager output contract (OUTCOME: etc.)
  ...
prompt_template: |             # task framing, rendered by the step as usual
  ...
budget_usd: 0.50
```

- A profile is a hive iff it has a `hive:` key. Hive profiles MUST
  NOT require `model:`; validation requires `manager` (non-empty)
  and at least one worker with a non-empty `profile` name.
- Members are profile NAMES resolved through ProfileLoader at run
  time (default profiles dir). Unknown member names are an
  infra-failure at execution time, not a load-time error (member
  files may not exist yet when the hive is authored).
- A hive member that is itself a hive is rejected at execution time
  (no nesting — one level of fan-out).

## Execution semantics (run_hermes_chat)

`run_hermes_chat(profile, user_prompt, cwd, timeout)` checks
`profile.hive` first; if set, `_run_hive` executes:

1. **Workers — concurrent.** Each worker member runs
   `run_hermes_chat(worker_profile, user_prompt + role_line, cwd,
   timeout)` on a ThreadPoolExecutor (hermes calls are blocking
   subprocesses; threads suffice, no asyncio in this layer). The
   role line is `"\n\nYour role in this hive: {role}"` appended to
   the step-rendered prompt. The worker member's own system_prompt
   applies — that is the role's flavor.
2. **Partial failure is survivable.** A worker that returns
   infra-failure/timeout still contributes its (error-labeled)
   output to the manager. If ALL workers fail, `_run_hive` returns
   infra-failure immediately without burning a manager call.
3. **Manager — synthesis.** The manager call uses the manager
   member's MODEL with the HIVE profile's system_prompt (the output
   contract lives there — the step renders from the hive profile).
   The manager user prompt is: the original step prompt + each
   worker output labeled with role/profile/model + an instruction
   to synthesize one final answer honoring the system prompt's
   output contract (e.g. the line-anchored `OUTCOME: <word>`).

## Result aggregation

- outcome / branch / session_id: from the manager result (the
  manager is the hive's voice).
- cost_usd: sum of worker + manager costs (the step's cost ledger
  records one row; per-member rows would require a step contract
  change, which is out of scope).
- raw_output: the manager's raw output followed by a
  `--- worker transcripts ---` appendix with each worker's labeled
  raw output. Rationale: issue #50 taught that unrecoverable model
  output is undebuggable; the worktree is deleted at run end.
- duration_s: wall-clock of the whole hive (workers run in
  parallel, so it is max(worker) + manager, not the sum).

## v2 surface

- Rust `Profile` struct gains `hive: Option<HiveConfig>`;
  parse_profile_yaml reads the block, write_profile serializes it
  (surgical merge — unknown keys still preserved).
- ProfileEditor: a "Hive" section with an enable toggle, a manager
  dropdown (existing profile names), and worker rows
  (profile dropdown + role text + remove) with an add-worker
  button. Enabling hive mode relaxes the model-required validation;
  the model picker is hidden in hive mode.
- ProfileChatPanel's yaml schema prompt gains the hive block so
  chat-generated profiles can be hives too.

## Non-goals

- Nested hives, dynamic worker counts, manager-worker dialogue
  loops (CrewAI's full back-and-forth). One fan-out, one synthesis.
- Per-member cost ledger rows (needs step contract change).
- First-success-parallel MoA (that's a `moa:` strategy question,
  not a hive).
