# Proposal: hive manager routing (manager decides which workers fire)

## Why

The manager loop (2026-09-10) still opens with a mandatory round-0
fan-out: every worker runs the full task whether or not the ticket
needs them. The operator's model — matching CrewAI's hierarchical
process — is that the manager routes: a researcher worker should
not fire on a well-documented ticket, but SHOULD fire mid-loop if
implementation uncovers a question. Nothing runs unless the
manager delegates it.

## What changes

- `_run_hive` drops the mandatory round-0 fan-out. The manager's
  FIRST turn sees the task + roster and decides: delegate (one or
  more workers, parallel), or finalize immediately (trivial ticket
  → zero worker cost).
- Role annotations move onto every worker invocation (delegation
  prompts carry "Your role in this hive: X") so a worker fired
  mid-loop still knows its role.
- Worker profiles are pre-validated at hive start; if ALL workers
  fail to load, the hive aborts before the first manager call
  (the old all-dead guard, preserved).
- Loop, cap, session threading, result contract unchanged.

## Capabilities

### Modified capabilities

- `hive-profiles`: worker execution becomes manager-routed; the
  fixed round-0 fan-out is removed.

## Impact

- v1: `src/gameplan/hermes.py` (`_run_hive` restructure), tests.
- v2: hive-section helper copy + generator prompt wording only.
- Cost: strictly less than the fan-out version on any hive where
  not every worker is needed — workers that never fire cost zero.
