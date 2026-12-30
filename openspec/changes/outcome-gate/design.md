## Context

The hermes wrapper (`src/gameplan/hermes.py:_parse_output`) returns:

```
HermesResult(
    outcome: "fixed" | "already-fixed" | "cannot-fix" | "infra-failure"
           | "rejected" | "needs-human" | "verifying" | "verified"
           | "fetched" | "unknown",
    ...
)
```

The runner's retry policy (`src/gameplan/runner.py:47`):

```python
RETRYABLE_FAILURE = ("infra_failure", "parse_miss")
```

So `infra_failure` already retries, `parse_miss` already retries, but
`cannot-fix` does not (it falls through to the runner's halt logic).

## Goals / Non-Goals

**Goals:**
- Explicit mapping table for hermes outcome -> step outcome, for `do_attempt_fix` and `do_validate_fix`.
- Unit tests pinning the mapping.

**Non-Goals:**
- Changing the hermes parser's outcome vocabulary.
- Changing the runner's retry logic.

## Decisions

### Decision: mapping lives in the step, not the hermes parser

Hermes returns the raw outcome; the step normalizes it. Keeps
hermes CLI-agnostic.

### Decision: `discovered-on-main` is the new success-without-commit outcome

`already-fixed` semantically means "the fix exists on main." The
runner should not retry. Mapping to `discovered-on-main` makes the
intent explicit at the step level.

### Decision: passthrough for unknown outcomes

If hermes returns an outcome we don't recognize, the step should
pass it through unchanged rather than silently mapping to `unknown`.

## ASCII Sketch — mapping table

```
do_attempt_fix:
  hermes.fixed            -> step.success
  hermes.already-fixed    -> step.discovered-on-main   (is_on_main=True)
  hermes.cannot-fix       -> step.cannot-fix           (no retry)
  hermes.needs-human      -> step.needs-human          (halt)
  hermes.infra-failure    -> step.infra-failure        (retry)

do_validate_fix:
  hermes.verified         -> step.success              (advance)
  hermes.rejected         -> step.rejected             (reframe/retry)
  hermes.infra-failure    -> step.infra-failure        (retry)
```

## Risks / Trade-offs

- **Adding a new outcome vocabulary element**: `discovered-on-main`
  is new. The runner's runner-time handling of this outcome is the
  SAME as `success` (advance the pipeline). No code change to runner
  needed; existing tests confirm.

## Open Questions

None.
