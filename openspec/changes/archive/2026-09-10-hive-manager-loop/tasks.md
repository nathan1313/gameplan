# Tasks

## 1. v1 plumbing

- [x] 1.1 run_hermes_chat: `resume_session` kwarg → `--resume <id>`
- [x] 1.2 profile.py: `hive.max_rounds` (default 6), parse + validate
      + round-trip

## 2. v1 manager loop

- [x] 2.1 Directive parser: DELEGATE/TASK blocks, FINAL block,
      parse-miss → whole output is FINAL
- [x] 2.2 _run_hive loop: round-0 fan-out, manager session threading,
      per-worker session threading, parallel DELEGATE execution
- [x] 2.3 Cap: forced synthesis turn at max_rounds; manager-turn
      infra retry once
- [x] 2.4 Result: FINAL outcome/branch/session, all-turns cost sum,
      round-by-round transcript appendix
- [x] 2.5 tests: parser, loop flow (delegation then FINAL), parallel
      delegations, re-delegation resumes worker session, cap forces
      synthesis, parse-miss finalizes, failure policies

## 3. v2 surface

- [x] 3.1 Rust + TS HiveConfig gains max_rounds (default 6); editor
      number input; round-trip test updated
- [x] 3.2 Generator chat prompt documents the loop + max_rounds

## 4. Verify

- [x] 4.1 pytest / vitest / cargo all green
- [x] 4.2 openspec validate hive-manager-loop --strict
