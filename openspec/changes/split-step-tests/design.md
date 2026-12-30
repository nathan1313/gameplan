## Context

`tests/test_steps.py` has grown to ~130 lines covering all 5 steps.
The epic #5 specifies the per-file layout. The split is mechanical.

## Goals / Non-Goals

**Goals:**
- One test file per step in `tests/test_steps/`.
- The recent `test_do_validate_fix_renders_repo_and_issue_number`
  regression test lands in `test_do_validate_fix.py`.
- Same pytest count after the split (no tests lost or duplicated).

**Non-Goals:**
- Adding new test coverage.
- Renaming existing tests.

## Decisions

### Decision: pure file move, no logic changes

Splitting tests should be a zero-logic change. If a test needs to
change shape to fit the per-file layout, that's a separate ticket.

## Risks / Trade-offs

- pytest's test discovery is unchanged (it globs `test_*.py` recursively).
- CI workflow doesn't reference test paths explicitly, so no CI update needed.

## Open Questions

None.
