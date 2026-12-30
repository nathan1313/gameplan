"""Scaffold templates and writers for `gameplan plan new` / `profile new`.

Issue #102. The CLI commands here close the operator authoring loop:
instead of opening an editor and writing YAML from memory, the operator
runs `gameplan plan new my-workflow` and gets a starter YAML on disk
that already passes `gameplan plan validate`. They edit from a known-good
starting point instead of guessing the schema.

The starter YAML is intentionally minimal:
- Plan: name + description + 3 canonical steps (fetch_issue → do_attempt_fix →
  do_create_pr). These are the same three steps every plan needs, in the same
  order. The operator adds / removes / reorders as needed.
- Profile: name + model block (provider + id from ~/.hermes/config.yaml
  default) + a 1-paragraph system prompt + a working prompt template that
  binds to the canonical state fields (repo, issue_number, issue.title,
  issue.body, branch) + a $0.05 budget.

Operators iterate by editing the YAML in $EDITOR. Comments at the top of
each starter point at the schema reference (`gameplan step list`,
`gameplan profile show <existing>`).
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Optional

import yaml


# -----------------------------------------------------------------
# Plan starter
# -----------------------------------------------------------------

# Starter plan YAML — comment header is intentionally thorough so the
# operator doesn't need to leave their editor to learn the schema.
_PLAN_STARTER_TEMPLATE = """\
# gameplan workflow: {name}
#
# Each step is one Python function (registered via `gameplan step list`).
# Steps run in declared order. A step that returns `defer: true` runs
# after every other non-deferred step has completed — useful for the final
# `do_create_pr` so a PR is only opened on a clean run.
#
# Schema (per step):
#   id:           step identifier (referenced by other steps for routing)
#   step:         registered step name (see `gameplan step list`)
#   profiles:     list of profile names from ~/.gameplan/profiles/
#   max_attempts: retry budget for this step (default 1; no retry)
#   timeout:      per-attempt wall-clock seconds
#   defer:        run after every non-deferred step completes (default false)
#   retry_on:     list of outcomes to retry on, e.g. [parse_miss, infra_failure]
#   skip_trivial: plan-level opt-in for do_validate_fix: skip review on trivial diffs
#   draft_pr:     do_create_pr opens as draft when true (default true)
#
# `profiles:` is a list because a step can run multiple profiles (MoA /
# mixture-of-agents). For a single-model step, just put one name.
#
# Validate: `gameplan plan validate {name}`
# Try it:   `gameplan run {name} --project owner/repo --ticket N --dry-run`

name: {name}
description: |
  A new gameplan workflow. Edit this description to describe what the
  workflow accomplishes end-to-end (one or two sentences).

steps:
  # Step 1: fetch the issue body + title + labels from GitHub.
  - id: fetch
    step: fetch_issue
    max_attempts: 2

  # Step 2: hand the issue off to the coder profile to attempt the fix.
  # Replace `coder-profile` with the profile you created via
  # `gameplan profile new coder-profile`.
  - id: code
    step: do_attempt_fix
    profiles:
      - coder-profile
    max_attempts: 3
    retry_on:
      - parse_miss
      - infra_failure

  # Step 3: open a draft PR. `defer: true` so the PR is only opened after
  # fetch + code both complete cleanly — a failed code step aborts before
  # the PR step runs.
  - id: pr
    step: do_create_pr
    max_attempts: 3
    retry_on:
      - failed
    defer: true
"""


def render_plan_starter(name: str) -> str:
    """Render the plan YAML starter for `name`.

    The starter passes `gameplan plan validate` against the registered
    step registry as long as the operator has created a profile named
    `coder-profile` (or edits this file to point at an existing one).
    """
    return _PLAN_STARTER_TEMPLATE.format(name=name)


# -----------------------------------------------------------------
# Profile starter
# -----------------------------------------------------------------

_PROFILE_STARTER_TEMPLATE = """\
# gameplan profile: {name}
#
# A profile is a model + system prompt + prompt template + budget cap.
# Steps reference profiles by name. Hive profiles orchestrate other
# profiles (see `hive:` block at the bottom).
#
# Schema:
#   name:           unique identifier (matches filename without .yaml)
#   model.provider: provider id from ~/.hermes/config.yaml (e.g. minimax, openrouter)
#   model.id:       model name the provider serves (e.g. MiniMax-M3)
#   model.base_url: optional override for OpenAI-compatible endpoints
#   system_prompt:  prepended to every call; tells the model WHO it is
#   prompt_template: rendered against state via `{{state.X}}` placeholders
#                   (supports dotted paths like `{{state.issue.title}}`)
#   budget_usd:     per-profile cap. Runner halts as `needs_human` if exceeded
#                   unless --allow-budget-overrun is passed.
#   parameters:     passthrough kwargs to the model (temperature, max_tokens, etc.)
#   hive:           optional orchestration block (manager + workers + max_rounds)
#
# Test:        `gameplan profile show {name}`
# Use in plan: `profiles: [{name}]`

name: {name}
model:
  provider: {provider}
  id: {model_id}
system_prompt: |
  You are an expert engineer working on a task delegated to you.
  Be precise, terse, and only change what the task requires.

  When you are done, emit a structured report at the END of your
  final message (plain text — no markdown emphasis on the field names):

    OUTCOME: <success | failure>
    SUMMARY: <one paragraph describing what you did>

prompt_template: |
  REPO: {{{{state.repo}}}}
  ISSUE: #{{{{state.issue_number}}}}
  TITLE: {{{{state.issue.title}}}}
  BODY:
  {{{{state.issue.body}}}}

  Complete the task described in the issue body. Commit any changes
  to the current branch (the orchestrator has already created a
  worktree for you). End your final message with the structured
  report above.

budget_usd: 0.05
parameters:
  temperature: 0.7
  max_tokens: 8000

# Optional hive orchestration block. Uncomment to make this profile
# a manager that delegates to worker profiles. A hive has no model of
# its own — the manager profile's model is used for synthesis; workers
# run their own profiles in parallel.
#
# hive:
#   manager: {name}
#   max_rounds: 6
#   workers:
#     - profile: worker-profile-name
#       role: short role label (e.g. "researcher", "writer")
"""


def render_profile_starter(name: str, provider: str, model_id: str) -> str:
    """Render the profile YAML starter for `name`.

    `provider` / `model_id` come from `~/.hermes/config.yaml` default,
    read by `default_model_from_hermes_config`. The operator edits
    the result to swap in any other provider/model.

    Note the doubled `{{{{` in the prompt_template: this string is
    used as a `.format()` template, so literal `{` / `}` for the YAML
    state placeholders must be doubled. The output YAML contains the
    canonical single-brace `{{state.X}}` placeholders.
    """
    return _PROFILE_STARTER_TEMPLATE.format(
        name=name,
        provider=provider,
        model_id=model_id,
    )


# -----------------------------------------------------------------
# Hermes config reader (for default model)
# -----------------------------------------------------------------

# Conservative regex fallback: if we can't parse ~/.hermes/config.yaml
# for any reason (missing, malformed, different schema), fall back to
# a generic OpenAI-compatible model id. The operator can edit the
# starter to swap in their actual provider.
_FALLBACK_PROVIDER = "openai"
_FALLBACK_MODEL_ID = "gpt-4o"


def default_model_from_hermes_config(
    config_path: Optional[Path] = None,
) -> tuple[str, str]:
    """Return (provider, model_id) from ~/.hermes/config.yaml's `model:` block.

    The hermes config file is YAML; we look for `model.default` and
    `model.provider`. Missing keys fall back to `_FALLBACK_*` so a
    malformed config never blocks scaffolding.
    """
    path = config_path or Path(os.path.expanduser("~/.hermes/config.yaml"))
    if not path.exists():
        return _FALLBACK_PROVIDER, _FALLBACK_MODEL_ID
    try:
        # Use the safe loader — hermes config may contain comments
        # and odd structure; we only read two scalar fields.
        data = yaml.safe_load(path.read_text())
    except Exception:
        return _FALLBACK_PROVIDER, _FALLBACK_MODEL_ID
    if not isinstance(data, dict):
        return _FALLBACK_PROVIDER, _FALLBACK_MODEL_ID
    model = data.get("model") or {}
    if not isinstance(model, dict):
        return _FALLBACK_PROVIDER, _FALLBACK_MODEL_ID
    provider = model.get("provider") or _FALLBACK_PROVIDER
    model_id = model.get("default") or _FALLBACK_MODEL_ID
    return str(provider), str(model_id)


# -----------------------------------------------------------------
# File writers with overwrite protection
# -----------------------------------------------------------------


class ScaffoldExistsError(FileExistsError):
    """Raised when the scaffold target file already exists.

    Distinguishes this from generic FileExistsError so the CLI can
    surface a clean "pass --force to overwrite" message instead of a
    raw traceback.
    """


def write_plan_starter(
    name: str,
    plans_dir: Path,
    *,
    force: bool = False,
) -> Path:
    """Write a starter plan YAML to `plans_dir/<name>.yaml`.

    Returns the path written. Raises ScaffoldExistsError if the file
    already exists and `force` is False.
    """
    plans_dir = Path(plans_dir).expanduser()
    plans_dir.mkdir(parents=True, exist_ok=True)
    target = plans_dir / f"{name}.yaml"
    if target.exists() and not force:
        raise ScaffoldExistsError(
            f"plan {name!r} already exists at {target}. "
            f"Pass --force to overwrite, or pick a different name."
        )
    target.write_text(render_plan_starter(name))
    return target


def write_profile_starter(
    name: str,
    profiles_dir: Path,
    *,
    provider: Optional[str] = None,
    model_id: Optional[str] = None,
    from_existing: Optional[str] = None,
    force: bool = False,
) -> Path:
    """Write a starter profile YAML to `profiles_dir/<name>.yaml`.

    Three modes:
    - Default (no flags): render a fresh starter with the operator's
      default model from `~/.hermes/config.yaml`.
    - `--from <existing>`: copy the existing profile verbatim and
      rename it. Useful for "I want a k2.5 variant of example-coder".
    - `--provider X --model-id Y`: render a starter with explicit
      provider / model id (overrides the hermes config default).

    Returns the path written. Raises ScaffoldExistsError if the file
    already exists and `force` is False. Raises FileNotFoundError if
    `--from` references a profile that doesn't exist.
    """
    profiles_dir = Path(profiles_dir).expanduser()
    profiles_dir.mkdir(parents=True, exist_ok=True)
    target = profiles_dir / f"{name}.yaml"

    if from_existing is not None:
        # Copy mode: read the source profile, rename, write to target.
        # We use yaml.safe_load / dump so the operator gets a clean
        # # comment header rendered by render_profile_starter; if they
        # want byte-identical copies they can use `cp`.
        from gameplan.profile_loader import ProfileLoader  # local import
        loader = ProfileLoader(profiles_dir)
        try:
            src = loader.load(from_existing)
        except Exception as e:
            raise FileNotFoundError(
                f"profile {from_existing!r} not found in {profiles_dir}: {e}"
            ) from e
        # Round-trip via to_yaml(): the Profile class owns the canonical
        # serialization (preserves comment-friendly structure, omits
        # runtime fields like source_path). We override the name on
        # the loaded profile before dumping so the new file is named
        # correctly. asdict() would leak the source_path (a Path) into
        # yaml.safe_dump which can't represent it.
        src.name = name
        body = src.to_yaml()
    else:
        # Fresh starter mode: provider/model_id may be explicit or from
        # the hermes config default.
        if provider is None or model_id is None:
            default_provider, default_model_id = default_model_from_hermes_config()
            if provider is None:
                provider = default_provider
            if model_id is None:
                model_id = default_model_id
        body = render_profile_starter(name, provider, model_id)

    if target.exists() and not force:
        raise ScaffoldExistsError(
            f"profile {name!r} already exists at {target}. "
            f"Pass --force to overwrite, or pick a different name."
        )
    target.write_text(body)
    return target


# -----------------------------------------------------------------
# $EDITOR support
# -----------------------------------------------------------------

# Editors we'll try in order if neither $EDITOR nor $VISUAL is set. The
# choice prefers GUI editors (Code, then vim) because operators often
# run `gameplan plan edit` from a non-interactive shell where `vi` would
# work but be unpleasant.
_EDITOR_FALLBACKS = (
    "code",   # VS Code (the operator's primary editor per profile)
    "cursor", # Cursor editor (if installed)
    "vim",
    "vi",
    "nano",
)


def find_editor() -> Optional[str]:
    """Return the operator's editor command, or None if none is available.

    Checks $VISUAL, then $EDITOR, then falls back to a list of common
    GUI / terminal editors that exist on PATH. Returns None only if no
    editor is configured AND none of the fallbacks are on PATH — in
    which case the CLI tells the operator to set $EDITOR.
    """
    import shutil
    for var in ("VISUAL", "EDITOR"):
        v = os.environ.get(var)
        if v:
            return v
    for cand in _EDITOR_FALLBACKS:
        if shutil.which(cand):
            return cand
    return None
