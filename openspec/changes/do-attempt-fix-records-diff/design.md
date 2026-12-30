## Context

The hermes-call LOGIC stays the same; this change captures what
changed. The diff is between origin/main and the resulting branch;
it is the same diff that do_validate_fix will review.

## Goals / Non-Goals

**Goals:**
- Capture the diff in AttemptFixResult.
- Carry it forward to subsequent steps.

**Non-Goals:**
- Per-file diff statistics (only a unified diff string is in scope).
- Persisting the diff to disk (currently inline-only).
- Computing the diff inside do_attempt_fix when the step is mocked
  in tests (the test mocks subprocess.run; the diff capture uses
  get_branch_diff which is also testable).

## Decisions

### Decision: use branch.get_branch_diff()

`get_branch_diff(cwd, branch)` already exists in src/gameplan/branch.py
and returns a unified diff. Reuse it rather than re-implementing.

### Decision: 8000-char truncation

The full diff can be large (hundreds of KB for big changes). 8000
chars is the same truncation the runner uses for raw_output. The
truncation marker is a clear "[truncated]" suffix so consumers
know they have a partial diff.

### Decision: empty diff on already-fixed

When is_on_main=True, the branch has no commits ahead of main; the
diff is empty by definition. Don't fake a diff from origin/main.
