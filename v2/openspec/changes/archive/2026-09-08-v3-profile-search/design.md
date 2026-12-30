# Design: v3-profile-search

## Context

`/profiles` is a 3-column grid: list on the left, editor on
the right. We need a search input above the list that filters
the entries as the operator types. The list is in-memory
(`useState<Profile[]>`), so filtering is `O(n)` per keystroke.

## Decisions

### Substring vs fuzzy

Substring match (`name.toLowerCase().includes(q.toLowerCase())`).
Rationale: profiles have meaningful kebab-case names
(`example-coder`, `example-validator`) that operators
type verbatim. Fuzzy adds complexity for marginal gain.

### Search fields

- `name` (kebab-case, always present)
- `display_name` (human-readable, set in YAML; falls back to name)
- `model_id` (e.g. `MiniMax-M3`, `anthropic/claude-3.5-sonnet`)

The operator searching for "claude" or "minimax" finds the right
profile even if they don't remember the exact name.

### Keyboard shortcuts

- `/` from anywhere on the page focuses the search input.
- `Esc` while focused clears the query and blurs.
- `Enter` selects the first match if nothing is selected yet.

### Empty / no-match state

- Empty query: render the full list unchanged.
- Query with no matches: show "No profiles match `<q>`" and
  the existing Copy-to-new button is unaffected (Copy always
  available).

### Layout

```
┌─ Profiles ────────────────┐
│ Search: [example-c___]   │  <- new
│ ─────────────────────────  │
│ • example-coder           │  <- filtered
│ • example-coder-k25          │
│ • example-coder-k27          │
└───────────────────────────┘
```

The search input sits above the list with a thin border,
`type="search"` so the browser's native clear (x) button works.

## Risks

- `useState`-based filter rebuilds the list every render.
  With 20-50 profiles this is fine; if it grows past 100 we
  can add `useMemo`.
- The `/` keyboard shortcut could clash with future text
  inputs. If we add another text input on the page, we'll
  need to scope the shortcut to "no input focused".
