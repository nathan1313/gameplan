# gameplan — modular multi-agent orchestrator

## What it is

`gameplan` is a CLI + (eventually) UI tool that runs a single issue end-to-end through a configurable chain of steps, where each step is bound to one or more **profiles** (model + system prompt + prompt template + budget). Profiles and gameplans are YAML files committed to the repo. Run history is in SQLite. Runs are isolated via per-run git worktrees.

## Why it exists

Hardcoding a fixed sequence of LLM models inside a monolithic pipeline script makes it brittle to swap models, iterate on prompts, or reuse workflows across repositories.

`gameplan` solves this with **three composable primitives: profile / step / gameplan.** Profiles are swappable YAML files, gameplans are declarative DAGs of named steps and profiles, and every run executes inside an isolated git worktree against a single ticket.

## Glossary

| Term | Definition |
|------|------------|
| **profile** | A YAML+Markdown bundle: model (provider + id), system prompt, prompt template with `{{state.X}}` interpolation, budget cap in USD, optional parameters (temperature, max_tokens). Files at `~/.gameplan/profiles/<name>.yaml`. |
| **step** | A Python function with a contract: `def step(state: RunState, profiles: list[Profile]) -> dict`. Pure-ish (no hidden state); declares inputs/outputs. Decorated with `@gameplan.step`. |
| **gameplan** | A DAG composition of steps + profiles. Files at `~/.gameplan/plans/<name>.yaml`. Validates at load time (every step is registered; every referenced profile exists). |
| **run** | A single execution of a gameplan against a specific (project, ticket). Has a UUID. Has its own git worktree under `~/.gameplan/worktrees/<run-id>/`. Has a row in `~/.local/share/gameplan/state.db`. |
| **operator** | You. The single human who runs gameplan. (Single-operator in v1; multi-user is v3+.) |

## What is NOT a hive

CrewAI's `crewai.Hive` is a parallel multi-agent collaboration pattern (one manager, multiple workers, parallel subtasks). That concept is NOT in scope here. If we ever want parallel-collaboration, it would be a profile-level feature where one profile is `parallel_collaboration(profile_a, profile_b, profile_c)` and the step decides how to aggregate the workers' outputs. Today the executor runs profiles **sequentially** with first-success semantics within a step.

## Top-level architecture

```
~/.gameplan/
├── profiles/                    # YAML files (committed)
│   ├── example-coder.yaml
│   ├── example-coder-fallback.yaml
│   ├── example-validator-alt.yaml
│   └── ...
├── plans/                       # YAML files (committed)
│   ├── example-default.yaml
│   ├── example-fast.yaml
│   └── ...
├── worktrees/<run-id>/          # auto-created per run
├── locks/<project>--autofix-NNN.lock   # PID + ts
├── logs/<run-id>/                # run logs (verbatim)
└── .cache/                      # cache for hermes chat, gh API responses

~/.local/share/gameplan/
└── state.db                     # SQLite, WAL mode
    ├── runs(run_id, ticket_id, project, status, started_at, ended_at, cost_usd, ...)
    ├── cost_ledger(run_id, profile, model, amount_usd, ts)
    └── ...

$HOME/gameplan/v2/                # Tauri desktop app (v2)
```

## Profile schema

```yaml
# ~/.gameplan/profiles/example-coder.yaml
name: example-coder
model:
  provider: minimax-oauth
  id: MiniMax-M3
  base_url: https://api.minimax.io/anthropic
system_prompt: |
  You are a senior software engineer working on the target repository.
  ...
prompt_template: |
  Issue: {{state.issue.title}}
  Body: {{state.issue.body}}
  Branch: {{state.branch}}
  ...
budget_usd: 0.05
parameters:
  temperature: 0.7
  max_tokens: 8000
moa:                             # optional: Mixture-of-Agents
  parallel: false
  strategy: first_success        # first_success | best_of_n | majority
```

## Step interface

```python
from gameplan.step import step
from gameplan.types import RunState

@step
def fetch_issue(state: RunState, profiles: list[Profile]) -> dict:
    """Fetch the GitHub issue and populate state.issue."""
    issue = gh.get_issue(state.ticket_id, state.project)
    state.issue = {
        "number": issue["number"],
        "title": issue["title"],
        "body": issue["body"],
        "labels": [l["name"] for l in issue["labels"]],
    }
    return {"outcome": "fetched"}
```

Each step returns a dict. The orchestrator merges the dict into `state.steps[step_name]`. Steps are pure-ish: they read `state`, mutate it, return a result dict. The orchestrator wraps each step in logging + cost-tracking + retry-on-error.

## Gameplan schema

```yaml
# ~/.gameplan/plans/example-default.yaml
name: example-default
description: Default example gameplan — coder → validator → tester.
steps:
  - id: fetch_issue
    step: fetch_issue
    profiles: []                  # no profile needed
    retry_on: [infra_failure]
    timeout: 60

  - id: do_attempt_fix
    step: do_attempt_fix
    profiles: [example-coder, example-coder-fallback]
    retry_on: [parse_miss, infra_failure]
    max_attempts: 3

  - id: do_validate_fix
    step: do_validate_fix
    profiles: [example-validator-alt]
    retry_on: [infra_failure]

  - id: do_run_tests
    step: do_run_tests
    profiles: [example-tester]
    defer: true                  # collect, run after all tickets in batch

  - id: do_create_pr
    step: do_create_pr
    profiles: []
```

The executor runs steps in declaration order (v1 — sequential only). DAG-style out-of-order dependencies are v2+.

## Concurrency model

Single operator, multiple concurrent runs (per the user's "I will launch it multiple times"):

- **Worktree isolation**: each run gets `~/.gameplan/worktrees/<run-id>/` and `git worktree add` to it. Cleanup on run completion unless `--keep-worktree`.
- **Lockfile**: per-issue lock at `~/.gameplan/locks/<project>--autofix-NNN.lock` with PID + timestamp. Stale lock detection via `kill -0`. `--on-lock=wait|fail|skip` controls behavior.
- **SQLite WAL**: `~/.local/share/gameplan/state.db` with WAL mode for concurrent readers + one writer. Per-run rows + per-profile cost entries.
- **GitHub PAT**: read from `gh auth token`. Exponential backoff on 429. Token pool (multiple PATs with rotation) is v2+.

## CLI surface (v1)

```bash
# Run a gameplan
gameplan run plan.yaml \
  --project example/project \
  --issue 573 \
  --profile-override coder=m3-fast \      # optional per-step override
  --on-lock wait \
  --keep-worktree

# Profile management
gameplan profile list
gameplan profile show example-coder
gameplan profile edit example-coder       # opens $EDITOR

# Gameplan management
gameplan plan list
gameplan plan validate example-default
gameplan plan show example-default

# Run history
gameplan runs list --since 7d
gameplan runs show <run-id>

# Cost
gameplan cost --month 2026-09 --project project

# Lock management
gameplan locks list
gameplan locks clean                # remove stale locks (kill -0 check)
```

## v1 scope

**Ships in v1**:
- Core executor: step runner, profile loader, plan loader, MoA-within-step logic
- 5 core steps: `fetch_issue`, `do_attempt_fix`, `do_validate_fix`, `do_run_tests`, `do_create_pr`
- Reusable YAML profiles per project
- Example plans (default + fast)
- CLI runner with worktree + lockfile + cost ledger + GitHub integration
- SQLite run history
- Tests: 80%+ coverage on core executor + profile loader + plan loader

**Deferred to v2+**:
- Tauri/React UI (drag-drop plan editor, hive editor, run dashboard)
- DAG-style step dependencies
- MoA across steps (parallel-collaboration profiles)
- Token pool for multi-PAT GitHub auth
- Multi-user support
- Auto-dispatch from GitHub labels

## Where this lives in the repo

```
nathan1313/gameplan/
├── SPEC.md                       # this file
├── README.md
├── pyproject.toml
├── src/
│   └── gameplan/
│       ├── __init__.py
│       ├── cli.py                # argparse entrypoint
│       ├── core/
│       │   ├── __init__.py
│       │   ├── state.py         # RunState Pydantic
│       │   ├── runner.py         # execute plan(state, worktree)
│       │   ├── lockfile.py       # ~/.gameplan/locks/
│       │   ├── worktree.py       # git worktree helpers
│       │   └── sqlite.py         # SQLite run-history
│       ├── step.py               # @step decorator + Step ABC
│       ├── profile.py            # Profile dataclass + loader
│       ├── plan.py               # Gameplan dataclass + loader
│       ├── github.py             # gh wrapper with 429 retry
│       ├── cost.py               # SQLite cost ledger
│       └── steps/
│           ├── __init__.py
│           ├── fetch_issue.py
│           ├── do_attempt_fix.py
│           ├── do_validate_fix.py
│           ├── do_run_tests.py
│           └── do_create_pr.py
├── profiles/                     # example profiles
│   ├── example-coder.yaml
│   ├── example-coder-fallback.yaml
│   ├── example-validator-alt.yaml
│   ├── example-validator.yaml
│   └── example-tester.yaml
├── plans/                         # example plans
│   ├── example-default.yaml
│   ├── example-fast.yaml
│   └── service-default.yaml
├── tests/
│   ├── test_runner.py
│   ├── test_profile_loader.py
│   ├── test_plan_loader.py
│   ├── test_lockfile.py
│   ├── test_worktree.py
│   ├── test_sqlite.py
│   └── test_steps/
│       ├── test_fetch_issue.py
│       ├── test_do_attempt_fix.py
│       └── ...
└── docs/
    ├── profile-schema.md
    ├── plan-schema.md
    └── concurrency-model.md
```

## Design choices

`gameplan` is intentionally minimal and declarative:
- Profile YAML files keep model routing, prompts, and budgets decoupled from Python code.
- Step implementations are small, testable functions with explicit state contracts rather than a monolithic flow class.
- Plans declare step graphs, conditional edges, and profile slotting directly in YAML rather than hardcoding a fixed model sequence.

## Open questions (locked out of v1)

- Profile budget enforcement across MoA steps — when a step has profiles=[a, b, c] and a succeeds, do b and c's budgets still count? v1: yes, conservative. v2: smarter.
- Plan versioning — does `example-default` change over time? v1: file mtime, last-loaded wins. v2: git history of plan YAML.
- Multi-tenant / multi-operator — v3+. Single operator in v1.
