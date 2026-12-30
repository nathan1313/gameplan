## 1. profileLoader

- [x] 1.1 v2/src/lib/profileLoader.ts with listProfiles() (stub for now).

## 2. ProfilePicker component

- [x] 2.1 v2/src/components/ProfilePicker.tsx with the dropdown.

## 3. StepNode extraction

- [x] 2.1 v2/src/components/StepNode.tsx (extracted from PlanCanvas).
- [x] 2.2 PlanCanvas uses StepNode.

## 4. Wire into Editor

- [x] 3.1 v2/src/routes/Editor.tsx passes onProfileChange to PlanCanvas.
- [x] 3.2 PlanCanvas passes onProfileChange to StepNode.

## 5. Tests

- [x] 4.1 ProfilePicker selection fires onChange.
- [x] 4.2 StepNode renders profile chips + picker.

## 6. Validation

- [x] 5.1 pnpm test passes.
- [x] 5.2 tsc --noEmit passes.
- [x] 5.3 openspec validate.
