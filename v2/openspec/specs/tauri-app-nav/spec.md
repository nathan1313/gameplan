# tauri-app-nav Specification

## Purpose
Top-level navigation for the gameplan-ui React app: how the operator
moves between the Editor, Profiles, Runs, and Issues surfaces.

## Requirements

### Requirement: Nav bar links to all four surfaces

The app header MUST render one navigation link per surface — Editor
(`/editor`), Profiles (`/profiles`), Runs (`/runs`), Issues
(`/issues`) — visible on every route.

#### Scenario: Operator clicks through all surfaces

- **WHEN** the operator clicks each nav link in turn
- **THEN** the corresponding route renders without a page reload

### Requirement: Active route is visually highlighted

The nav link matching the current route MUST be visually distinct
from the inactive links.

#### Scenario: Operator on /runs

- **WHEN** the current location is `/runs` (or `/runs/<run_id>`)
- **THEN** the Runs nav link is highlighted and the others are not

### Requirement: Plan deep-link route is registered

The router MUST register `/editor/:name` so a URL naming a plan
opens the editor on that plan directly.

#### Scenario: Operator opens /editor/example-default-createpr

- **WHEN** the location is `/editor/example-default-createpr`
- **THEN** the Editor loads the `example-default-createpr` plan without
  requiring the operator to pick it from the plan dropdown
