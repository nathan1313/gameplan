## 1. AttemptFixResult

- [ ] 1.1 Add `profile_used: str = ""` to AttemptFixResult.

## 2. do_attempt_fix

- [ ] 2.1 Refactor `run()` to iterate over profiles, calling
  `_attempt_one(profile, state)` per profile.
- [ ] 2.2 Continue on outcomes in {"parse_miss", "infra-failure"}.
- [ ] 2.3 Set profile_used on the returned AttemptFixResult.

## 3. Tests

- [ ] 3.1 Single-profile run: profile_used == profile[0].name.
- [ ] 3.2 MoA: profile[0] parse_miss -> profile[1] fixed -> outcome=success, profile_used=profile[1].name.
- [ ] 3.3 MoA: profile[0] cannot-fix -> returns cannot-fix, profile_used=profile[0].name (no fallback).
- [ ] 3.4 MoA: all profiles fail -> returns the last profile's outcome, profile_used=last_profile.name.

## 4. Validation

- [ ] 4.1 pytest baseline 145+ passing.
- [ ] 4.2 openspec validate do-attempt-fix-moa.
