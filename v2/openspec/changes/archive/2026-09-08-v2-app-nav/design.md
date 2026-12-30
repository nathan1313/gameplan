# Design: v2-app-nav

## Context

App.tsx predates the four surfaces — its header was written when
every route was a placeholder. Each surface shipped independently
(#25 DAG editor, #43 issue browser, #42 runs dashboard, #47 profile
editor) and none of them owned the header.

## Goals

- One-click movement between all four surfaces.
- Deep-linkable editor (`/editor/:name`) since Editor.tsx already
  reads `useParams<{ name }>` — the route was simply never
  registered.

## Decisions

- `NavLink` from react-router-dom (not hand-rolled `useLocation`
  checks): it gives active-state styling for free and is the
  idiomatic react-router pattern. For `/runs/:runId` detail pages,
  NavLink's default end-matching already treats `/runs/abc` as
  under `/runs` only when `end` is false — the Runs link stays
  highlighted on detail pages, which is what we want.
- No nested layout route — the header stays in App.tsx. Four links
  don't justify a layout-route refactor.

## Risks

- None material. Pure additive UI.
