# Proposal: hive profiles (parallel_collaboration)

## Why

gameplan's SPEC.md parks CrewAI's Hive concept as a profile-level
feature ("one profile is parallel_collaboration(profile_a, ...)").
Today a step lists multiple profiles and MoA runs them
sequentially with first-success fall-through — there is no way to
have several agents with different roles work the same prompt in
parallel and synthesize their outputs. The operator wants hives
creatable from the profile editor.

## What changes

- Profile schema gains an optional `hive:` block: a manager profile
  name plus a list of worker `{profile, role}` entries. Hive
  profiles still carry system_prompt + prompt_template (task
  framing + manager output contract) but no `model:` block.
- `run_hermes_chat` becomes hive-aware: workers run the step prompt
  concurrently (role-annotated), the manager model synthesizes all
  worker outputs into the step's expected output contract. Steps
  and the runner are unchanged — a hive profile drops into any
  step's profile list.
- The v2 profile editor gains a hive section: toggle, manager
  picker, worker rows (profile + role). write_profile round-trips
  the block.

## Capabilities

### New capabilities

- `hive-profiles`: schema, execution semantics (parallel workers +
  manager synthesis), cost/result aggregation, failure policy, and
  the v2 profile-editor surface for authoring hives.

### Modified capabilities

(none — MoA, plan schema, and step contracts are untouched)

## Impact

- v1: `src/gameplan/profile.py` (schema), `src/gameplan/hermes.py`
  (fan-out), new tests.
- v2: Rust `Profile` struct + parse/write, TS types, ProfileEditor.
- No changes to runner.py, step.py, or any step implementation.
