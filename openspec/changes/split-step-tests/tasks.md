## 1. Split

- [ ] 1.1 `tests/test_steps/test_fetch_issue.py` — `test_fetch_issue_step_instantiable` and any other fetch_issue tests.
- [ ] 1.2 `tests/test_steps/test_do_attempt_fix.py` — `test_do_attempt_fix_step_instantiable`.
- [ ] 1.3 `tests/test_steps/test_do_validate_fix.py` — `test_do_validate_fix_step_instantiable` + `test_do_validate_fix_renders_repo_and_issue_number`.
- [ ] 1.4 `tests/test_steps/test_do_run_tests.py` — `test_do_run_tests_step_instantiable`.
- [ ] 1.5 `tests/test_steps/test_do_create_pr.py` — `test_do_create_pr_step_instantiable`.

## 2. Cleanup

- [ ] 2.1 Delete `tests/test_steps.py`.

## 3. Validation

- [ ] 3.1 `pytest` — same test count as before (126 passing).
- [ ] 3.2 `openspec validate split-step-tests` (validates with skip_specs: true marker).
