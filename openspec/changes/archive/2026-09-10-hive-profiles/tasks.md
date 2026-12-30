# Tasks

## 1. v1 schema + execution

- [x] 1.1 Profile: parse `hive:` block (manager + workers[{profile, role}]),
      validate (manager required, ≥1 worker, model not required when hive set),
      round-trip in to_yaml
- [x] 1.2 hermes.py: `run_hermes_chat` dispatches hive profiles to
      `_run_hive`; workers concurrent (ThreadPoolExecutor), role line
      appended, member system_prompts honored
- [x] 1.3 Manager synthesis: manager member's model + hive profile's
      system_prompt; prompt = task + labeled worker outputs +
      synthesis instruction; result = manager outcome/branch +
      summed cost + worker transcripts appendix
- [x] 1.4 Failure policy: all-workers-failed → infra-failure without
      manager call; nested hive member → infra-failure; unknown
      member name → that worker contributes an error-labeled output
- [x] 1.5 tests/test_hive.py: schema parse/validate/round-trip,
      fan-out argv shape, synthesis prompt contents, failure policy,
      cost summing (stubbed HERMES_BINARY)

## 2. v2 bridge

- [x] 2.1 Rust Profile struct gains `hive: Option<HiveConfig>`;
      parse_profile_yaml + write_profile round-trip the block
- [x] 2.2 TS Profile type gains hive; profilesLoader passes it
      through

## 3. v2 UI

- [x] 3.1 ProfileEditor hive section: toggle, manager dropdown,
      worker rows (profile + role + remove), add-worker button;
      model picker hidden in hive mode; validation relaxed
- [x] 3.2 ProfileChatPanel schema prompt documents the hive block
- [x] 3.3 Tests: hive round-trip through parse/write (cargo),
      editor hive UI (vitest)

## 4. Verify

- [x] 4.1 pytest / vitest / cargo all green
- [x] 4.2 openspec validate hive-profiles --strict
