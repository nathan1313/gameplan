# gameplan

Modular multi-agent workflow orchestrator with swappable YAML model profiles, a visual DAG plan editor (Tauri + React), per-step prompt editing, SQLite run history, and git worktree isolation.

Instead of hardcoding a fixed chain of LLM models in Python, `gameplan` separates **profiles** (model + prompt + budget), **steps** (typed Python units with explicit contracts), and **gameplans** (DAGs of steps, conditional edges, retries, and gates).

See [SPEC.md](SPEC.md) for the architecture and [INSTALL.md](INSTALL.md) for installation instructions.

**New to gameplan?** Read [docs/getting-started.md](docs/getting-started.md) for an end-to-end walkthrough (install → quickstart → dry-run → real run → watch → debug → resume).

## Architecture

```mermaid
flowchart LR
    GH["GitHub Issues"] --> CLI["Python CLI & DAG Runner (src/gameplan)"]
    YAML["Plans & Model Profiles (~/.gameplan/*.yaml)"] --> CLI
    CLI --> WT["Isolated Git Worktrees"]
    CLI --> HIVE["Steps, MoA & Hive Delegation"]
    HIVE --> LLM["Swappable Model Providers"]
    CLI --> DB[("SQLite WAL State & Cost Ledger")]
    DB <--> GUI["Tauri v2 Rust + React DAG Editor (v2/)"]
    YAML <--> GUI
```

- **CLI & DAG Runner (`src/gameplan/`)** — Python 3.11+ executor with git worktree isolation, per-ticket lockfiles, SQLite WAL run history and cost ledger, Mixture-of-Agents (MoA) and Hive profiles, conditional DAG routing, bounded cycles, batch dispatch, and 25+ built-in steps.
- **Desktop GUI (`v2/`)** — Tauri v2 (Rust) + React + TypeScript + React Flow desktop app sharing the same `~/.gameplan/` YAML config and SQLite state DB as the CLI.
- **Reference Pipelines (`examples/pipelines/`)** — 24 runnable YAML pipeline templates covering risk-graded triage, test-gated merges, breaking-change guards, sibling overlap gates, cross-repo diff porting, and bounded self-healing loops.

## Quick start

```bash
# Install the CLI + dev/test dependencies (pytest, ruff, mypy)
pip install -e ".[dev]"

# Initialize local config dirs and starter plan/profile
gameplan quickstart

# Preview a run without invoking any model
gameplan run example-default --project owner/repo --ticket 123 --dry-run

# Verify the installation with the test suite
pytest --tb=short
```

If you only want the CLI without test extras, `pip install -e .` works standalone.

## v2 Desktop GUI

```bash
cd v2
pnpm install
pnpm tauri dev        # dev mode (Vite + Rust hot reload)
pnpm tauri build      # packaged desktop app
```

The GUI reads the same local state as the CLI across seven surfaces:

- **Editor** — drag-connect DAG editor over `~/.gameplan/plans/*.yaml`. Drag between node handles to create edges, assign per-step profiles, and save via the `save_plan` Tauri command while preserving unknown top-level keys. Cycles are detected and surfaced with non-blocking warnings.
- **Profiles** — interactive editor for `~/.gameplan/profiles/*.yaml` (`model_provider`, `model_id`, `base_url`, `budget_usd`, `system_prompt`, `prompt_template`) with debounced surgical saves, validation, profile cloning, search/filter (`/` to focus, `Esc` to clear), and live prompt preview against GitHub issues loaded via `gh issue view`.
- **Hive profiles** — manager-and-worker collaboration profiles where a manager delegates on-demand tasks via `DELEGATE:` blocks to workers running in parallel on persistent sessions and finalizes with `FINAL:`. See [openspec/specs/hive-profiles/spec.md](openspec/specs/hive-profiles/spec.md).
- **Runs** — live dashboard over the SQLite DB (`~/.local/share/gameplan/state.db`) with auto-refresh and per-step attempt trajectories.
- **Issues** — open issue browser across repos configured via `GAMEPLAN_REPOS` (comma-separated `owner/repo` list) that spawns detached `gameplan run` executions and tracks the resulting `run_id`.
- **OpenSpec** — dashboard at `/openspec` and artifact editor at `/openspec/editor/:changeName` walking the proposal → specs → design → tasks workflow, backed by the vendored `@fission-ai/openspec` CLI and mirrored via `gameplan openspec …`.
- **Settings** — configure default `projects_root`, default model provider/id, theme, and secrets file wiring.

### CLI & Secrets Resolution for the Desktop App

The GUI resolves the `gameplan` CLI in order: `GAMEPLAN_BIN`, `PATH`, `~/.local/bin/gameplan`, `/opt/homebrew/bin/gameplan`, `/usr/local/bin/gameplan`. Packaged macOS apps launched from Finder inherit launchd's minimal `PATH`, so symlink the CLI into `~/.local/bin`:

```bash
mkdir -p ~/.local/bin
ln -sf "$PWD/venv/bin/gameplan" ~/.local/bin/gameplan
```

Optional environment overrides: `GAMEPLAN_BIN`, `GAMEPLAN_PLANS_DIR`, `GAMEPLAN_PROFILES_DIR`, `GAMEPLAN_DB`, `GAMEPLAN_REPOS`. Health check while running: `curl http://127.0.0.1:14210/health`.

Secrets resolution checks `~/.env.secrets` → `~/.gameplan/.env.secrets` → `<cwd>/.env.secrets`. For cwd-independent loading from the GUI, place or symlink your secrets file at `~/.gameplan/.env.secrets` (`chmod 600`).

## Glossary

- **profile** — a YAML bundle: model provider/id, system prompt, `{{state.*}}` prompt template, and USD budget cap.
- **step** — a Python unit registered with `@step` implementing `(state, profiles) -> dict`.
- **gameplan** — a DAG composition of steps, conditional edges, retry policies, and profile bindings.

## Project layout

```
gameplan/
├── SPEC.md                       # architecture specification
├── INSTALL.md                    # installation and artifact build guide
├── README.md
├── pyproject.toml
├── src/gameplan/
│   ├── cli.py                    # CLI entrypoint
│   ├── core/                     # state, runner, lockfile, worktree, sqlite, migrations
│   ├── step.py                   # @step decorator + Step ABC
│   ├── profile.py                # Profile model + prompt rendering
│   ├── plan.py                   # Gameplan DAG model + validation
│   ├── github.py                 # gh wrapper with backoff
│   ├── hermes.py                 # model session runner
│   ├── jev.py                    # typed classifier integration
│   ├── cost.py                   # SQLite cost ledger
│   └── steps/                    # built-in workflow steps
├── profiles/                     # example profiles
├── plans/                        # example plans
├── examples/pipelines/           # reference DAG pipeline YAMLs
├── openspec/                     # specifications and archived changes
├── tests/                        # Python test suite
├── docs/                         # guides
└── v2/                           # Tauri v2 + React desktop GUI
    ├── src/                      # React + TypeScript + React Flow frontend
    └── src-tauri/                # Rust backend + Tauri IPC commands
```

## License

AGPL-3.0 — see [LICENSE](LICENSE).
