# Tasks: v3-openspec-wizard

## 1. Loader

- [ ] 1.1 v2/src/lib/openspecWizard.ts: loadWizard(changeName) -> {status, artifacts: {id -> body}}; one shot, parses bodies as needed for specs/tasks

## 2. Markdown helpers

- [ ] 2.1 v2/src/lib/specMarkdown.ts: parseSpecMarkdown(text) -> {requirementName, body, scenarios:[{name, when, then}]}[]; emitSpecMarkdown(structure) -> text
- [ ] 2.2 v2/src/lib/tasksMarkdown.ts: parseTasks(text) -> {id, label, done}[]; emitTasks(structure) -> text
- [ ] 2.3 v2/src/lib/specMarkdown.test.ts + tasksMarkdown.test.ts: round-trip cases

## 3. Editors

- [ ] 3.1 v2/src/components/ArtifactEditor.tsx: plain textarea with auto-save debounce + status text
- [ ] 3.2 v2/src/components/SpecEditor.tsx: structured requirement editor
- [ ] 3.3 v2/src/components/TasksEditor.tsx: checkbox list

## 4. Wizard route

- [ ] 4.1 v2/src/routes/OpenSpecEditor.tsx: sidebar + editor + Validate + Archive controls
- [ ] 4.2 Wire /openspec/editor/:changeName in App.tsx (replace placeholder)
- [ ] 4.3 Confirm dialog for Archive
- [ ] 4.4 Inline validation results panel

## 5. Tests

- [ ] 5.1 Round-trip tests for spec and tasks markdown helpers
- [ ] 5.2 OpenSpecEditor.test.tsx: loads status, renders sidebar; clicks blocked artifact shows waiting message
- [ ] 5.3 OpenSpecEditor.test.tsx: Save button calls writeArtifact and shows "Saved"
- [ ] 5.4 OpenSpecEditor.test.tsx: Archive button disabled when not planning complete; enabled otherwise
- [ ] 5.5 OpenSpecEditor.test.tsx: Archive success navigates back to /openspec
- [ ] 5.6 OpenSpecEditor.test.tsx: Validate shows success/failure inline

## 6. Verify

- [ ] 6.1 pnpm vitest run green
- [ ] 6.2 pnpm build green
- [ ] 6.3 openspec validate v3-openspec-wizard clean
