## Why

Sub-ticket #43 (epic #12, parent #27). The /issues page lets the
operator see open issues across configured repos and run gameplan
on a chosen issue+plan with one click. This change is the React
side; the Tauri commands (list_open_issues, spawn_run) are a
future paired sub-ticket.

For this commit: a stub issuesLoader that returns hardcoded
data (mirroring the profileLoader stub from #39), so the React UI
is testable end-to-end before the Rust side lands.

## What Changes

- v2/src/lib/issuesLoader.ts: listOpenIssues() -> Promise<Issue[]> (stub for now).
- v2/src/routes/Issues.tsx: real list view (replaces placeholder).
  Renders one row per issue with a "Run with plan X" button.
- v2/src/components/IssueRow.tsx: extracted row component.
- 1+ Vitest test for the row + the run-button click.

## Capabilities

### New Capabilities
- `tauri-issue-browser`: the React-side issue browser. Stubbed for v2.7.3; wired to the real Tauri command once #TBD lands.

## Impact

- v2/src/lib/issuesLoader.ts (new)
- v2/src/routes/Issues.tsx (rewrite)
- v2/src/components/IssueRow.tsx (new)
- Tests: v2/src/routes/Issues.test.tsx
