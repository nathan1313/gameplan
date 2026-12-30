# Installing gameplan

This document covers installing `gameplan` (v0.3.2) on macOS or Linux for
local, single-operator use from source, a built wheel, or a local desktop app build.

## What's new in v0.3.2

Minor release over v0.3.1. Six commits, four new step types, one
new CLI subcommand, three DB-schema improvements.

### New step types

- **`do_wait_for_overlap`** — file-glob sibling gating. Waits
  only for in-flight runs whose `file_paths` intersect the
  supplied fnmatch globs. Two PRs touching disjoint files don't
  block each other; two PRs touching `src/runner.py` serialize.
- **`do_get_run_files`** — reads a target run's `file_paths`
  into `state.file_paths`. Foundation for the overlap gate.
- **`do_wait_for_related`** (already in v0.3.1) — coarse sibling
  gating. Now paired with the overlap variant for finer control.
- **`do_dispatch_batch`** + `gameplan run --detach` daemon mode
  — fan out a sub-plan across many tickets in parallel. Polls
  status files, aggregates outcomes. Compose with
  `do_wait_for_related` for cross-PR sibling coordination.

### Improvements

- **`gameplan run --detach`** daemon now reads the actual final
  status from the DB row instead of collapsing every non-zero
  exit code to `"failed"`. This was the cause of `do_halt`
  being misclassified as batch failure.
- **`do_dispatch_batch`** accepts `state.dispatch_halt_treatment`
  (`"failure"` / `"success"` / `"infra-failure"`) to control
  how halted children are aggregated.
- DB: `runs.file_paths` (TEXT, JSON-encoded list, v3 migration)
  for cross-PR file overlap queries.
- DB: `get_run_by_project_ticket` helper — replaces the legacy
  before/after DB-diff race in `--detach` recovery.

### Example pipelines added

- `parallel-ticket-dispatch.yaml` — `do_dispatch_batch` + `gameplan run --detach`
- `serial-sibling-gate.yaml` — `do_wait_for_related` gates flanking `do_create_pr`
- `inspect-sibling-files.yaml` — `do_get_run_files` read path
- `overlap-gate.yaml` — `do_wait_for_overlap` glob-based gating
- `self-healing-merge.yaml` (v0.3.1) — bounded DAG cycles

If you installed v0.3.1, `pip install --upgrade gameplan` (or
`pip install --force-reinstall` on the v0.3.2 wheel) gets you all
the new step types without touching the .app. The GUI doesn't
yet surface the new state keys differently (cycle visit counts,
file_paths column, sibling-gate results) — those are visible
via `gameplan runs show <run-id> --json` instead.

## What you get

Two artifacts, install independently or together:

| Artifact | What it does | Install command |
|---|---|---|
| `gameplan-0.3.2-py3-none-any.whl` | The CLI (`gameplan` command, used for actual work) | `pip install gameplan-0.3.2-py3-none-any.whl` |
| `gameplan-ui.app` (Tauri v2 binary, ad-hoc signed) | Optional GUI — DAG plan editor, profile chat, live run dashboard | Drag to `/Applications` |

The CLI is what you actually run for pilot work. The GUI is for
ad-hoc editing and inspection. They share the same SQLite database
(default: `~/.local/share/gameplan/state.db`) and the same
`~/.gameplan/` config directory.

## Prerequisites

- **macOS 13+** (Apple Silicon strongly recommended; x86_64 untested)
- **Python 3.11+** (`brew install python@3.11` or use the system
  Python if it's new enough)
- **Git** (Xcode Command Line Tools: `xcode-select --install`)
- For the GUI only: nothing — the .app is fully self-contained

### Optional — for `do_jev_classify`

The Jev step uses the TypeSafe AI System One API, not the local LLM
profiles. To use it, set `TYPESAFE_API_KEY` in `~/.gameplan/.env.secrets`
(see Step 3 below). Without it, `do_jev_classify` returns
`outcome="infra-failure"` with a clear error message — the rest of
gameplan works fine.

Get a key at https://typesafe.ai — pricing is $0.042/MTok input,
output is free.

## Step 1: install the CLI

```bash
# Option A — from the wheel in this repo (you already have it)
pip install dist/gameplan-0.3.2-py3-none-any.whl --force-reinstall

# Option B — from the GitHub release (after tagging)
pip install "git+https://github.com/nathan1313/gameplan@v0.3.2"
```

Verify:

```bash
gameplan --version
# expected: gameplan 0.3.2

gameplan doctor
# expected: green/yellow/red per-subsystem summary
```

If `gameplan doctor` reports any red subsubsystems, the README's
[Troubleshooting](#troubleshooting) section has the canonical fixes
for each.

## Step 2: install the GUI (optional)

The .app is in `v2/src-tauri/target/release/bundle/macos/` (after
building locally) or in the GitHub release assets.

```bash
# Drag-install
open /path/to/gameplan-ui.app
# (macOS may refuse to open unsigned/ad-hoc-signed binaries on first
# launch. If so, right-click the app → Open → Open in the dialog.
# After this you can double-click normally.)
```

The GUI calls `gameplan` via the same Python entry point under the
hood, so install the CLI first.

## Step 3: first-run

```bash
# Initialize local state (creates ~/.local/share/gameplan/, ~/.gameplan/)
gameplan init

# Wire model API keys. gameplan reads from ~/.gameplan/.env.secrets
# (chmod 600). Two keys are commonly needed:
#   - OPENROUTER_API_KEY  (for gameplan's LLM profiles, optional —
#                          gameplan also falls back to `gh auth token`
#                          for GitHub ops)
#   - TYPESAFE_API_KEY    (for do_jev_classify, optional)
printf 'OPENROUTER_API_KEY=your-key-here\n' >> ~/.gameplan/.env.secrets
printf 'TYPESAFE_API_KEY=your-key-here\n' >> ~/.gameplan/.env.secrets
chmod 600 ~/.gameplan/.env.secrets

# Verify
gameplan secrets check
gameplan doctor
```

`gameplan doctor` reports which subsystems are wired and which are
red — only `Installation` and `Database` are mandatory; the rest
depend on which steps you actually use.

## Step 4: try the new Jev step

```bash
# Verify Jev is wired
gameplan step info do_jev_classify | head -20
# expected: shows parameters, expected outcomes, source path

# Live end-to-end (uses your TYPESAFE_API_KEY)
gameplan --help
# (the `do_jev_classify` step is callable from a plan YAML; see
#  docs/getting-started.md for a worked example)
```

## Step 5: install the example pipelines

Six reference pipelines ship with the wheel at `examples/pipelines/`:

| Plan | What it does |
|---|---|
| `risk-graded` | Jev score triage — skip trivial tickets to humans, run the pipeline only on medium/high |
| `self-merge` | Validator + auto-merge; halts on rejection or merge conflicts |
| `test-gated-merge` | Tests as a hard gate before PR open and merge |
| `route-and-dispatch` | Jev choice routing to per-team coder profiles (billing/tech/sales) |
| `breaking-change-guard` | Jev noul pre-merge check that halts on breaking API changes |
| `trust-ladder` | Composite — risk triage + tests + validator + breaking-change + auto-merge |

```bash
# Copy the examples to your plans dir
cp examples/pipelines/*.yaml ~/.gameplan/plans/

# Verify they load
gameplan plan validate risk-graded
gameplan plan validate trust-ladder

# Use one
gameplan run --plan trust-ladder --ticket <owner>/<repo>#<issue>
```

Each plan's source YAML is heavily commented with the design rationale.
Read them before customizing — the outcome names on edges are the
load-bearing contract (e.g. Jev score outcomes are `high`/`medium`/`low`,
not 0/1/2).

## Step 6: try `do_recall_prior_runs`

The recall step queries state.db for prior runs of the same ticket
(useful when a ticket re-appears after a botched run). It writes
`state.recall_prior_runs` as a list of compact summaries.

```bash
gameplan step info do_recall_prior_runs
# expected: lists recall_ticket_id, recall_project, recall_match_strategy,
# recall_branch, recall_limit, recall_status_filter, recall_min_steps,
# recall_since

# In a plan YAML, drop it before the coder step:
#   - id: recall
#     step: do_recall_prior_runs
#     profiles: []
#     # The runner auto-fills recall_ticket_id / recall_project from
#     # the run's ticket context.
#   - id: code
#     step: do_attempt_fix
#     profiles: [example-coder]
#     retry_on: [parse_miss, infra_failure]
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| `gameplan: command not found` after `pip install` | Your shell's `PATH` doesn't include pip's bin dir. For Homebrew Python on Apple Silicon: `python3 -m pip install --user gameplan-0.3.2-py3-none-any.whl`, then `export PATH=$HOME/Library/Python/3.11/bin:$PATH`. Or use `uv tool install` to get an isolated venv. |
| macOS Gatekeeper blocks `gameplan-ui.app` | Ad-hoc signature is fine on this Mac but other Macs in the same iCloud chain may quarantine. Right-click → Open → Open. Apple Developer ID-signing is not yet wired. |
| `ImportError: No module named pydantic` | The wheel ships these deps. Re-install with `--force-reinstall`. |
| `gameplan doctor` red on "Secrets: TYPESAFE_API_KEY" | Add `TYPESAFE_API_KEY=...` to `~/.gameplan/.env.secrets` (chmod 600). Only needed if you use `do_jev_classify`. |
| `gameplan doctor` red on "Secrets: OPENROUTER_API_KEY" | Add `OPENROUTER_API_KEY=...` to `~/.gameplan/.env.secrets` (chmod 600). Needed for any LLM-backed step. |
| `do_jev_classify` returns `outcome="infra-failure"` with "TYPESAFE_API_KEY not set" | See above. |
| `do_jev_classify` returns `outcome="infra-failure"` with HTTP 422 | You hit the wire-format bug fixed in `1d806f6`. Update to v0.3.2 — `pip install --upgrade gameplan` or `--force-reinstall` the v0.3.2 wheel. |
| GUI opens but says "Python CLI not found" | Tauri looks for `gameplan` on `PATH`. Install the CLI first (Step 1). |

## Building from source

To build the wheel locally:

```bash
python -m pip install --quiet build
python -m build
# → dist/gameplan-0.3.2-py3-none-any.whl
```

To rebuild the .app + .dmg:

```bash
cd v2
pnpm install --frozen-lockfile
pnpm exec tauri build
# → v2/src-tauri/target/release/bundle/macos/gameplan-ui.app
# → v2/src-tauri/target/release/bundle/dmg/gameplan-ui_0.3.2_aarch64.dmg
```

Signed/notarized bundles need an Apple Developer ID + signing
identity configured locally — out of scope.
