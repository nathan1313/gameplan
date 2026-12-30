# Tasks: v3-openspec-dashboard

## 1. Loader

- [ ] 1.1 v2/src/lib/openspecLoader.ts: loadDashboard(root?) -> {changes, specs, currentVersion, latestVersion}; one-shot fetch + typed result
- [ ] 1.2 v2/src/lib/openspecLoader.test.ts: mocked invoke, asserts the parallel fetch shape

## 2. Dashboard route

- [ ] 2.1 v2/src/routes/OpenSpec.tsx: header (root, version, Update badge), tabs, changes list, specs list, New Change form
- [ ] 2.2 v2/src/components/NewChangeForm.tsx: name + goal inputs, submit calls openspec_new_change, inline error
- [ ] 2.3 v2/src/components/ChangeCard.tsx: one row per change (name, progress, lastModified relative, status pill, link to editor)
- [ ] 2.4 Reuse StatusPill for the three new variants (no-tasks, in-progress, complete)

## 3. App router

- [ ] 3.1 v2/src/App.tsx: register /openspec route (deep-linkable)

## 4. Tests

- [ ] 4.1 OpenSpec.test.tsx: renders empty state when no changes
- [ ] 4.2 OpenSpec.test.tsx: renders 3 change cards from mocked loader
- [ ] 4.3 OpenSpec.test.tsx: New Change form calls invoke and navigates on success (MemoryRouter)
- [ ] 4.4 OpenSpec.test.tsx: New Change form shows inline error on server-side Err
- [ ] 4.5 OpenSpec.test.tsx: Specs tab swap renders the catalog
- [ ] 4.6 OpenSpec.test.tsx: Update badge appears when latestVersion > currentVersion

## 5. Verify

- [ ] 5.1 pnpm vitest run green
- [ ] 5.2 pnpm build green
- [ ] 5.3 openspec validate v3-openspec-dashboard clean
