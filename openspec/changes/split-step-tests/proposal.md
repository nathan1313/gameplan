## Why

The epic #5 specifies `tests/test_steps/` as a directory with one file
per step (`test_fetch_issue.py`, etc.). The current repo has a single
flat file `tests/test_steps.py`. Splitting is mechanical but a
prerequisite for keeping step tests close to the steps they exercise
as the codebase grows.

## What Changes

- Move tests out of `tests/test_steps.py` into `tests/test_steps/test_<step>.py` files, one per step.
- Delete `tests/test_steps.py`.
- No test logic changes — pure reorganization.

## Capabilities

(No capability changes — this is a pure refactor.)

`skip_specs: true` — see `.openspec.yaml`.
