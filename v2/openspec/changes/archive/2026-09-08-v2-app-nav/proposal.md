# Proposal: v2-app-nav

## Why

The four v2 surfaces (Editor, Profiles, Runs, Issues) shipped as
separate tickets, but App.tsx never got navigation — the header is
static text reading "placeholder surfaces" and each route is only
reachable by typing its URL. A GUI the operator can't click through
is not finished.

## What Changes

- App.tsx header gains a nav bar with links: Editor, Profiles, Runs,
  Issues. Active route highlighted.
- The "v2 — placeholder surfaces" subtitle is removed; the surfaces
  are no longer placeholders.
- The `/editor/:name` route param Editor.tsx already reads via
  `useParams` gets registered so plan-deep-links work.

## Capabilities

- `tauri-app-nav` (new): top-level navigation between the four
  surfaces.

## Impact

- `v2/src/App.tsx` only. No Rust changes. No loader changes.

Closes #52.
