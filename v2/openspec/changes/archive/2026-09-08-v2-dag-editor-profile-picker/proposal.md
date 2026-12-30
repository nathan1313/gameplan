## Why

Sub-ticket #39. Each step in the DAG editor needs a profile picker
so the operator can change which profile runs the step. The picker
needs (a) the available profile names and (b) a callback that updates
the parent step's profiles[].

## What Changes

- v2/src/components/ProfilePicker.tsx: a dropdown listing profile names, with an onChange callback.
- v2/src/components/StepNode.tsx: split out from PlanCanvas so the picker can be embedded per node (was inline before).
- v2/src/lib/profileLoader.ts: listProfiles() -> Promise<string[]> (calls invoke('list_profiles')).
- v2/src/lib/runsLoader.ts: no change.

## Capabilities

### New Capabilities
- `tauri-dag-profile-picker`: the per-step profile picker component.

## Impact

- v2/src/components/ProfilePicker.tsx (new)
- v2/src/components/StepNode.tsx (new, split from PlanCanvas)
- v2/src/lib/profileLoader.ts (new)
- v2/src/components/PlanCanvas.tsx (refactor: StepNode extracted)
- v2/src/routes/Editor.tsx (passes onProfileChange through)
