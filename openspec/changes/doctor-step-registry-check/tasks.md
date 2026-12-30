## 1. Discovery function

- [x] 1.1 Add `discover_step_files()` helper in `src/gameplan/step_registry.py` (new file) that walks `src/gameplan/steps/*.py`, parses each `name = "..."` line, returns a set of declared names. Handles syntax errors silently (per spec scenario "Malformed file skipped silently").

- [x] 1.2 Unit tests for the discovery function: single-name, multi-class, __init__.py excluded, malformed-file skipped.

## 2. Doctor integration

- [x] 2.1 In `src/gameplan/cli.py:cmd_doctor`, add a "Step registry" section between "Locks" and "Vendored OpenSpec bin" (per design: cheap check, surfaces registration gap).

- [x] 2.2 Wire `discover_step_files()` + `all_step_names()` into the section. RED if any declared name is not in the registry. YELLOW if registry is empty. OK otherwise.

- [x] 2.3 Update tests/test_doctor.py with three new test cases (GREEN / RED / YELLOW) + latency assertion.

## 3. Validation

- [x] 3.1 `openspec validate doctor-step-registry-check` (validates the proposal + spec format).

- [x] 3.2 `pytest tests/test_doctor.py -q` (existing + new tests pass).

- [x] 3.3 `pytest -q` (no regressions).

- [x] 3.4 Manual smoke test: temporarily add a step file without an `__init__.py` import, run `gameplan doctor`, confirm RED with the missing name. Restore the import.
