"""`gameplan quickstart` — issue #117.

Idempotent first-run scaffold:
- Ensures ~/.gameplan/{plans,profiles,worktrees,locks} exist.
- Writes a starter plan if none exists (unless --force is needed).
- Writes a starter profile if none exists.
- Prints a 3-line next-steps hint.

The starter plan and profile come from the existing scaffold templates
(`write_plan_starter`, `write_profile_starter` from scaffold.py). This
module is the orchestrator; the actual templates live in scaffold.py.
"""

from __future__ import annotations

from pathlib import Path

from gameplan.scaffold import (
    ScaffoldExistsError,
    write_plan_starter,
    write_profile_starter,
)


GAMEPLAN_ROOT = Path("~/.gameplan").expanduser()
PLANS_DIR = GAMEPLAN_ROOT / "plans"
PROFILES_DIR = GAMEPLAN_ROOT / "profiles"
WORKTREES_DIR = GAMEPLAN_ROOT / "worktrees"
LOCKS_DIR = GAMEPLAN_ROOT / "locks"

DEFAULT_STARTER_PLAN = "starter-workflow"
DEFAULT_STARTER_PROFILE = "starter-profile"


class QuickstartError(Exception):
    """Raised when quickstart fails for a recoverable reason."""


def ensure_dirs() -> list[Path]:
    """Create the ~/.gameplan subdirs if missing. Returns the list of
    created paths (existing paths are not in the list)."""
    created: list[Path] = []
    for d in (PLANS_DIR, PROFILES_DIR, WORKTREES_DIR, LOCKS_DIR):
        if not d.exists():
            d.mkdir(parents=True, exist_ok=True)
            created.append(d)
    return created


def write_starter_plan(force: bool = False) -> tuple[Path, bool]:
    """Write the starter plan to PLANS_DIR/DEFAULT_STARTER_PLAN.yaml.

    Returns (path, created). If the file already exists and force=False,
    created=False and no write happens.
    """
    target = PLANS_DIR / f"{DEFAULT_STARTER_PLAN}.yaml"
    if target.exists() and not force:
        return target, False
    try:
        # write_plan_starter raises ScaffoldExistsError if force=False and
        # the file exists. We've already guarded above.
        return write_plan_starter(DEFAULT_STARTER_PLAN, PLANS_DIR, force=force), True
    except ScaffoldExistsError:
        return target, False


def write_starter_profile(force: bool = False) -> tuple[Path, bool]:
    """Write the starter profile to PROFILES_DIR/DEFAULT_STARTER_PROFILE.yaml.

    Returns (path, created). If the file already exists and force=False,
    created=False and no write happens.
    """
    target = PROFILES_DIR / f"{DEFAULT_STARTER_PROFILE}.yaml"
    if target.exists() and not force:
        return target, False
    try:
        return write_profile_starter(DEFAULT_STARTER_PROFILE, PROFILES_DIR, force=force), True
    except ScaffoldExistsError:
        return target, False


def next_steps_hint() -> str:
    """3-line next-steps hint for the operator after quickstart."""
    return (
        f"Edit your plan:    $EDITOR {PLANS_DIR / (DEFAULT_STARTER_PLAN + '.yaml')}\n"
        f"Edit your profile: $EDITOR {PROFILES_DIR / (DEFAULT_STARTER_PROFILE + '.yaml')}\n"
        f"Preview a run:     gameplan run {DEFAULT_STARTER_PLAN} "
        f"--project owner/repo --ticket N --dry-run"
    )


def run_quickstart(force: bool = False) -> tuple[list[Path], list[Path], list[Path]]:
    """Run the full quickstart sequence. Returns (created_dirs, written_plans,
    written_profiles) — each list contains paths that were actually created
    or written (not pre-existing).

    Order:
    1. Ensure dirs (idempotent).
    2. Write starter plan if not present (unless --force).
    3. Write starter profile if not present (unless --force).
    """
    created_dirs = ensure_dirs()
    plan_path, plan_created = write_starter_plan(force=force)
    profile_path, profile_created = write_starter_profile(force=force)
    written_plans = [plan_path] if plan_created else []
    written_profiles = [profile_path] if profile_created else []
    return created_dirs, written_plans, written_profiles
