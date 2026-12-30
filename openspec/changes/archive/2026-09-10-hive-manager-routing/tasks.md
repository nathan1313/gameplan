# Tasks

## 1. v1

- [x] 1.1 _run_hive: pre-validate worker members (all-unloadable →
      infra-failure before any manager call)
- [x] 1.2 Manager-first loop: turn 1 = task + roster + "delegate or
      finalize"; no mandatory fan-out
- [x] 1.3 Role annotation on every worker invocation (round-0 line
      becomes per-delegation line)
- [x] 1.4 Tests: manager-skips-unneeded-worker (zero worker calls),
      mid-loop delegation of a previously-unfired worker, role line
      present on delegation prompts, all-unloadable abort; rework
      stub-based fan-out tests into scripted-fake form

## 2. v2 copy

- [x] 2.1 Editor hive-section helper text: manager routes workers
- [x] 2.2 Generator prompt: "workers fire only when the manager
      delegates"

## 3. Verify

- [x] 3.1 pytest / vitest / cargo green; openspec validate --strict
