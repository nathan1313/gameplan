## Why

`gameplan doctor` covers seven subsystems (secrets, DB, plans dir,
profiles dir, locks, migrations, vendored openspec bin) but does not
validate the **step registry**.

A step file added under `src/gameplan/steps/` without a corresponding
import in `__init__.py` is silently absent from the registry. The
class definition still loads, but the `@step` decorator never runs on
it, so:

- The runner raises "step not registered" when the operator tries to
  run a plan that references the step.
- The GUI's `list_step_types` does not show it.
- No operator-visible warning surfaces until someone tries to USE the
  step — by which point a plan is mid-execution and the failure is
  confusing.

**Concrete incident:** v0.3.2 cycle shipped three step classes
(`DoNotifyStep`, `DoOpenspecReadStep`, `DoOpenspecNewStep`) with the
`@step` decorator but missing from `__init__.py`. `gameplan doctor`
reported GREEN the entire time. The bug was caught by a manual audit
script that diff'd filesystem against the registry, not by anything
the operator sees in normal use.

## What Changes

- Add a "Step registry" section to `gameplan doctor` that diff's the
  filesystem against the live registry.
- Walk `src/gameplan/steps/*.py` (skipping `__init__.py`), parse each
  file for the class-level `name = "do_xxx"` attribute, and compare
  against `all_step_names()`.
- Report RED when any step file's `name` is not registered.
- Report the exact names + the fix command (`add to
  src/gameplan/steps/__init__.py`).
- New tests in `tests/test_doctor.py` cover the GREEN / RED / YELLOW
  states.

## Capabilities

### Modified: `doctor`

Adds the step-registry check to the existing diagnostic surface.
Existing checks (secrets, DB, plans dir, profiles dir, locks,
migrations, vendored openspec bin) are unchanged.

## Notes

- This change does NOT auto-register orphan steps — the import in
  `__init__.py` is the explicit hand-off the operator writes, and we
  don't want to silently introduce side effects during the doctor
  pass.
- The check runs the same code path as `cmd_run` (which already
  validates plans against the registry), so the implementation is
  small: extract the discovery loop and call it from `cmd_doctor`.
