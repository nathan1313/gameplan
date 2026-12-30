## Context

The `gameplan doctor` command surfaces operator-facing diagnostics
(secrets wiring, DB integrity, lock contention, plan/profile
readability, vendored dependency health). It exits RED on critical
issues, YELLOW on warnings, GREEN otherwise.

Today, the check is silent on a specific class of bug: a step file
defined under `src/gameplan/steps/` but never imported into
`__init__.py`. Such a file's `@step` decorator never runs, so the
class never registers. Plans referencing the step fail at parse-time
with a confusing "step not registered" error rather than surfacing
the obvious cause: the file exists on disk but isn't wired up.

## Goals / Non-Goals

**Goals:**
- Detect unregistered step files in `src/gameplan/steps/`.
- Surface the exact missing names + the fix command in the doctor
  output.
- Keep the check fast (sub-second) — it's a one-shot diagnostic.
- Test coverage for GREEN / RED / YELLOW states.

**Non-Goals:**
- Auto-registering orphan steps (the `__init__.py` import is an
  explicit hand-off; silently registering breaks the operator's mental
  model of which steps are part of the registry).
- Validating the runtime behavior of registered steps (existing
  runner does that).
- Detecting duplicate `name = "..."` strings across files (handled by
  the `@step` decorator at import time; a separate concern).

## Decisions

### Decision: walk filesystem, parse `name = "..."` literally

We grep each `do_*.py` file for the class-level `name = "..."`
attribute and compare to `all_step_names()`. This matches what the
`@step` decorator registers. We do NOT import the modules ourselves
because that's exactly what `__init__.py` is for — if the operator
imports the module from `__init__.py`, the registration already
happens at import time and the check is a no-op.

### Decision: RED severity, not YELLOW

A step file on disk that's not registered is broken from the
operator's perspective — they probably expect it to work. YELLOW
would suggest "informational"; RED is the right signal.

### Decision: fix command in the RED line

The RED message includes "add to src/gameplan/steps/__init__.py" so
the operator doesn't have to look up the location.

## Open Questions

None.
