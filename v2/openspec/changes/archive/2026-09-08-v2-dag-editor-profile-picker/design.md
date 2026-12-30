## Decisions

### Decision: profile list comes from listProfiles()

The list of available profiles lives at ~/.gameplan/profiles/. The
picker reads it via listProfiles(), which calls the Tauri
list_profiles command (a future sub-ticket adds the Rust side; for
now, a stub loader returns a hardcoded list so the UI can be built).

### Decision: step.profiles is a list (not a single string)

v1 gameplan supports multiple profiles per step (MoA). The picker
adds to the list. The spec for #31 (MoA scaffolding) describes
the fallback logic; this ticket is just the picker.
