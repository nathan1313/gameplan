# Design: v3-openspec-dashboard

## Context

This is the first React surface for the openspec workflow. The
bridge (#58) returns typed JSON. The dashboard consumes it via the
`openspec.ts` wrappers. New patterns established here will be
reused by the wizard (#60) and the Update button (#61).

## Goals

- One screen the operator opens daily to "what's open / start new"
- All bridge calls go through `v2/src/lib/openspec.ts` — never
  directly through `invoke`.
- No data fetching library (no SWR / RTK Query). A small
  `openspecLoader.ts` with manual `useEffect` + `useState` is
  sufficient for a single screen with a refresh button.

## Decisions

- **Data flow**: `OpenSpec.tsx` calls `loadDashboard()` on mount and
  after each mutation (create, archive). No polling — the wizard
  (#60) refreshes its own data when it transitions; the dashboard
  refreshes when it regains focus (visibilitychange).
- **Relative time**: a tiny inline formatter ("3h ago", "2d ago",
  "12m ago") — no date-fns / dayjs dependency for one use case.
- **Status pill reuses StatusPill.tsx** from the run dashboard.
  Add a new variant for "no-tasks" / "in-progress" / "complete".
- **Tabs are state, not routes.** /openspec is a single page;
  active tab is `useState<'changes' | 'specs'>`. Switching tabs
  doesn't push history (URL stays /openspec) — saves a router
  refactor for what's essentially UI state.
- **Update button**: this change ships the badge + label only.
  The actual upgrade action is part of #61 (separate change for
  review isolation). The button is rendered but disabled with a
  tooltip "Update flow ships in #61" until that change lands.

## Risks

- A real project with N>50 changes would need pagination or
  search. Out of scope for v1 — gameplan currently has ~15.
