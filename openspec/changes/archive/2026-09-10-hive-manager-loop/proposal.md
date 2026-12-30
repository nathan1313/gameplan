# Proposal: hive manager loop (CrewAI-style multi-round hives)

## Why

The shipped hive (2026-09-10) is one fan-out + one synthesis: workers
never see each other, the manager cannot request rework. The
operator's verdict: "this version offers little to no value" — the
point of a hive is the CrewAI hierarchical loop, where the manager
delegates, reviews, and re-delegates until the work is right.

## What changes

- `run_hermes_chat` gains session resume (`--resume <session_id>`),
  exposing the hermes session threading the GUI chat already uses.
- `_run_hive` becomes a manager loop: round 0 fans out to all
  workers in parallel (preserving the multi-perspective start);
  the manager then runs rounds of DELEGATE / FINAL decisions.
  Workers keep their sessions across rounds, so "address point 2"
  builds on that worker's own prior attempt.
- The manager emits structured directives (`DELEGATE: <worker>` +
  `TASK:` lines, or `FINAL:`). Multiple DELEGATE blocks in one turn
  execute in parallel.
- New optional `hive.max_rounds` (default 6). Reaching the cap
  forces one final synthesis turn. The GUI hive section gains a
  max-rounds field.

## Capabilities

### Modified capabilities

- `hive-profiles`: execution semantics change from single-round
  fan-out/synthesis to a manager-driven multi-round loop with
  per-worker session persistence.

## Impact

- v1: `src/gameplan/hermes.py` (resume + loop), `profile.py`
  (max_rounds), tests.
- v2: HiveConfig structs (Rust + TS) gain max_rounds; editor field.
- Cost: bounded at (workers + 1 + max_rounds) manager/worker calls;
  all turns still land in the raw_output transcript appendix.
