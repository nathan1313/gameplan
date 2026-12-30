# Getting Started with Gameplan

End-to-end walkthrough: install → first run → edit a plan → real run → watch → debug.

Estimated time: **10 minutes** if you've already cloned the repo and have Python/Rust/Node available; 30 minutes from scratch including installs.

## Who this is for

You're an operator with a single machine who wants to drive a "fly-able" agentic workflow loop:

- Profile a model (system prompt + model id)
- Define a sequence of steps (fetch issue → fix code → test → PR)
- Run it against an issue
- Watch it live
- Debug failures
- Resume when it gets stuck

You do **not** need to read source to get value out of this. The CLI + GUI are the operator surface. You only descend into source if you're authoring new step classes or debugging unusual failures.

## What this is not

- **Not a multi-user service.** Single-operator, single-machine. The lockfile prevents two runs against the same `(project, ticket)` from running at once, but two operators on different machines can step on each other.
- **Not a hosted product.** You install from source. No upgrades auto-apply.
- **Not a generic agent framework.** Gameplan assumes a specific DAG shape: profile-driven steps, worktree-per-run, GitHub-issue-oriented. If you don't need that shape, this is overkill.

## 1. Install

### Prerequisites

- macOS (tested on 26.6.2) or Linux
- Python 3.11+
- Node 18+ (for the v2 GUI)
- pnpm (`brew install pnpm` or `npm i -g pnpm`)
- Rust (only needed if you build the GUI Tauri shell from source; pre-built binaries are not shipped)
- git

### Clone and set up

```bash
git clone https://github.com/nathan1313/gameplan.git ~/dev/gameplan
cd ~/dev/gameplan

# Python venv (uv or python3-venv both work)
python3 -m venv venv
./venv/bin/pip install -e ".[dev]"

# v2 GUI (only if you want the GUI; CLI alone is fine)
cd v2
pnpm install
cd ..

# Tauri (only for GUI in desktop mode)
cd v2/src-tauri
cargo build
cd ../..
```

### Verify

```bash
./venv/bin/python -m gameplan.cli --help
./venv/bin/python -m gameplan.cli doctor
```

`doctor` should print a green summary. Yellow/red lines include the exact next command to run.

## 2. Wire your model secrets

Gameplan inherits from the v1 hermes conventions. Your model keys live in a secrets file (`~/.gameplan/.env.secrets` or one of the search-path candidates).

```bash
# Wire your secrets file: must be an absolute path to a readable file
./venv/bin/python -m gameplan.cli secrets wire /absolute/path/to/your/.env
```

A sample `.env` looks like:

```
OPENAI_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...
MINIMAX_API_KEY=...
```

If you don't have a model key yet, get one from your provider (OpenAI, Anthropic, OpenRouter, MiniMax) and put it in a file like `~/.config/gameplan/secrets/.env`.

### Verify

```bash
./venv/bin/python -m gameplan.cli secrets check
```

Should print `wired: true`.

## 3. First run with `quickstart`

`quickstart` scaffolds a working plan + profile in `~/.gameplan/plans/` and `~/.gameplan/profiles/` so you can run a real pilot in <60 seconds:

```bash
./venv/bin/python -m gameplan.cli quickstart
```

This creates:
- `~/.gameplan/plans/example-default-createpr.yaml` — a 5-step plan: fetch → attempt-fix → validate → run-tests → create-PR.
- `~/.gameplan/profiles/default.yaml` — a profile pointing at your default provider/model.

## 4. Dry-run before spending

Always dry-run a new plan before a real run. Dry-run renders the prompts and per-step budgets without invoking the model:

```bash
./venv/bin/python -m gameplan.cli run example-default-createpr \
    --project <owner>/<repo> \
    --ticket <issue_number> \
    --dry-run
```

If you see something wrong in the rendered prompts (wrong system message, missing context), edit `~/.gameplan/plans/example-default-createpr.yaml` and re-dry-run.

## 5. Real run

```bash
./venv/bin/python -m gameplan.cli run example-default-createpr \
    --project <owner>/<repo> \
    --ticket <issue_number>
```

The runner:
1. Acquires a lock for `(project, ticket)`.
2. Creates a worktree under `~/.gameplan/worktrees/<run_id>/`.
3. Walks the DAG, instantiating each step.
4. Persists every attempt to `~/.local/share/gameplan/state.db`.
5. Cleans up the worktree at the end (unless `--keep-worktree`).

The CLI prints `run_id=...` at the end. Save this — you'll need it to debug.

### Stop on first failure

By default, the runner halts on the first failed step (status=`failed` or `needs_human`). To force it to keep going:

```bash
--on-lock wait         # wait if a lock is held (default: fail)
--allow-budget-overrun  # ignore per-profile budget_usd caps
```

## 6. Watch it live

```bash
./venv/bin/python -m gameplan.cli watch <run_id>
```

Polls every second (configurable via `--interval`). Prints `status`, cumulative cost, and the current step's outcome. Ctrl-C to exit cleanly.

## 7. Debug a failure

When a run fails (or needs human attention), the CLI prints a `Next:` block:

```
Next:
  gameplan runs show <run_id>     # full trajectory + raw_output of the failing step
  gameplan run <plan> --project <owner>/<repo> --ticket <N> --only-step <step_id>     # replay the failing step
```

`runs show` prints per-step results: outcome, summary, raw_output (the model's response verbatim), cost.

```bash
./venv/bin/python -m gameplan.cli runs show <run_id>
```

To see only the failing steps:

```bash
./venv/bin/python -m gameplan.cli runs show <run_id> --failure-only
```

## 8. Resume from where it failed

If your run died at step 4 of 5 and you don't want to redo steps 1-3:

```bash
./venv/bin/python -m gameplan.cli run <plan> \
    --project <owner>/<repo> \
    --ticket <issue_number> \
    --continue-from <old_run_id>
```

This:
1. Reads step_results for the old run.
2. Drops the already-succeeded steps from the front of the plan.
3. Starts a new run at the first failed step.
4. Seeds the carry-forward from the prior run's persisted summaries so the new run sees the same state the failed run saw.

The old run record is preserved. The new run gets a fresh run_id.

## 9. Cap your spend

To prevent runaway spend on long runs:

```bash
./venv/bin/python -m gameplan.cli run <plan> \
    --project <owner>/<repo> \
    --ticket <N> \
    --max-cost 5.00
```

When cumulative cost exceeds $5.00, the runner halts with `status=budget_exceeded`. The persisted cost reflects what was actually spent.

## 10. Where to find the GUI

```bash
cd ~/dev/gameplan/v2
pnpm dev
```

Vite serves the GUI on http://localhost:1420. Without the Tauri shell, the GUI runs in "preview mode" — a banner at the top tells you commands are mocked. To get the real Tauri shell:

```bash
cd v2/src-tauri
cargo run
```

This builds and launches the desktop app. Tauri commands then talk to the actual gameplan CLI on your machine.

## 11. Common gotchas

- **`Secrets not wired`**: run `gameplan secrets wire <path>` then verify with `gameplan secrets check`.
- **`project_dir does not exist`**: the repo needs to be checked out locally. Default search paths are `projects_root` (from `~/.gameplan/gui-settings.yaml`), `~/<repo>`, `~/<repo>_repo`, `~/dev/<repo>`. Override with `--project-dir`.
- **`LockfileHeld`**: another run is in progress against the same `(project, ticket)`. Wait or `--on-lock steal`.
- **`Plan not found`**: run `gameplan quickstart` or `gameplan plan new <name>`.
- **`runs show` shows "running" for a run that died**: the runner was killed mid-step. Run `gameplan runs prune --keep-failure 5` to clean up zombies.
- **DB is huge**: prune with `gameplan runs prune --older-than 30d`.

## 12. Upgrading

```bash
cd ~/dev/gameplan
git pull --rebase
./venv/bin/pip install -e ".[dev]" --upgrade
cd v2 && pnpm install && cd ..
cd v2/src-tauri && cargo build && cd ../..
```

Schema changes are applied automatically via the migration system (#151) on next `gameplan` invocation. `gameplan doctor` will surface any issue.

## 13. Where to go from here

- **Author new steps**: read `src/gameplan/steps/` for examples, then write your own subclass of `Step` and register via `@step`.
- **Custom plan templates**: `~/.gameplan/plans/<name>.yaml`. DAG, profiles, retries all configurable.
- **GUI features**: see `v2/src/routes/` for the route tree. Light-mode toggle is functional (#140 + #158: chrome + content both flip). The `/openspec` dashboard now has a "Long-term specs" section beneath the changes list (driven by the same 3-second tick as the rest of the dashboard) — click any capability name to land on `/openspec/spec/<capability>`, which renders `spec.md` / `delta.md` / `tasks.md` as raw markdown (no renderer, just `<pre>`); tabs are hidden when the sibling file is missing. Backed by the new `openspec_read_spec` and `openspec_list_specs` Tauri commands in `v2/src-tauri/src/openspec.rs`, which walk `<repo>/openspec/specs/` directly without shelling out to the vendored CLI.

### Jev (TypeSafe AI) classification steps

Gameplan has a first-class step type, `do_jev_classify`, that calls TypeSafe AI's [Jev (System One)](https://typesafe.ai) classifier — a fast (~70-500 ms), cheap ($0.042 / MTok input, output free) model that returns typed, calibrated probabilities instead of generated text. Jev answers three question shapes (`noul` for yes/no, `choice` for 1-of-N up to 255 options, `score` for weighted values across 2-10 ordered levels), and the step converts the answer into a directly-routable `outcome` so DAGs can branch on it via `Edge.condition` — no text parsing. The credential is `TYPESAFE_API_KEY` in `~/.gameplan/.env.secrets` (auto-loaded by `load_secrets`). Example plan YAML:

```yaml
steps:
  - id: route
    step: do_jev_classify
    profiles: []
  - id: billing_team
    step: <your-billing-handler>
    profiles: [billing-handler]
  - id: triage_human
    step: needs_human
    profiles: []
edges:
  - {source: route, target: billing_team, condition: billing}
  - {source: route, target: triage_human, condition: other}
```

State keys the step reads: `jev_state`, `jev_question_type` (`noul` / `choice` / `score`), `jev_instructions`, `jev_criteria` (for `choice`), `jev_levels` (for `score`), `jev_threshold` (default 0.5), `jev_question_id` (default `"main"`), `jev_model` (default `"jev-latest"`). Outcomes: noul → `pass` / `fail`; choice → the chosen option id; score → `high` (>=0.66) / `medium` (>=0.33) / `low`.
- **Telemetry/observability**: not built in. Add your own logging on top of the `step_results` table — it has every attempt's outcome, summary, branch, raw_output, cost_usd, ts.
- **Plan from the terminal**: `gameplan openspec chat <owner>/<repo> <issue>` opens an interactive REPL on the same JSONL log the GUI's IssuePlanner reads and writes. Start a chat in the GUI, walk away, resume in the terminal — same conversation, same file at `~/.gameplan/planning-sessions/<owner>/<repo>/<issue>.jsonl`. Type `:q` (or Ctrl-D / Ctrl-C) to exit; pass `--model minimax/MiniMax-M3` to override the profile's model for that session only; pass `--change-name issue-174-renaming-thing` to seed the change name on every row (the GUI picks it up on reload).

## 14. When you need help

- `gameplan doctor` — one-shot self-diagnostic.
- `gameplan --help` + `<subcommand> --help` — discoverable surface.
- `gameplan openspec --help` — CLI wrapper around the vendored
  `@fission-ai/openspec` bin (init / list / new / validate / archive
  / write / show / bin). `gameplan openspec bin` prints the resolved
  bin path; `gameplan openspec init <dir>` initializes an OpenSpec
  root in any directory.
- `git log --oneline | head` — recent changes.

When you file an issue, include:
- `gameplan doctor` output.
- The failing `run_id` (`gameplan runs list` to find it).
- `gameplan runs show <run_id> --failure-only`.
- Your OS + Python/Rust/Node versions.
