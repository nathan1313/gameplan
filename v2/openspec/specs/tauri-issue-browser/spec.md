# tauri-issue-browser Specification

## Purpose
The React-side issue browser. Consumes a list of open issues and
a list of plan names; the operator picks a plan and clicks "Run"
to fire the spawn_run command.

## Requirements

### Requirement: /issues lists open issues

The /issues page MUST render a row per issue returned by
issuesLoader.listOpenIssues().

#### Scenario: empty list shows the empty state
- **WHEN** the loader returns []
- **THEN** the page shows "(no open issues)".

#### Scenario: row shows all required fields
- **WHEN** an issue has number=122, title="Title field comma", repo="example/project", labels=["bug", "ios"], age="3d"
- **THEN** the row shows those fields and a "Run with plan X" button.

### Requirement: Run button spawns the run

The "Run with plan X" button MUST call issuesLoader.spawnRun(repo,
issueNumber, planName) when clicked.

#### Scenario: clicking Run fires spawnRun
- **WHEN** the operator selects plan "example-default" and clicks Run on issue #122
- **THEN** spawnRun is called with ("example/project", 122, "example-default").
