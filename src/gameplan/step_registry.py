"""Step registry helpers.

`discover_step_files()` walks `src/gameplan/steps/*.py` and parses
each file for the class-level `name = "..."` attribute. The doctor
uses this to diff the filesystem against the live registry and
surface step files that exist on disk but are not imported into
`__init__.py` (so their `@step` decorator never runs and the class
never registers).

Issue #204 — `gameplan doctor` should catch orphan step files.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

# Default location of the steps package. Override via the env var
# GAMEPLAN_STEPS_DIR for tests that plant a custom tree.
_STEPS_DIR_ENV = "GAMEPLAN_STEPS_DIR"

# Matches `    name = "do_xxx"` or `    name = 'do_xxx'` at class-body
# indent (4 spaces). We intentionally don't try to parse the AST — a
# regex is faster, doesn't import the module (which is the entire
# point of this check), and is robust enough for the well-formed
# shape every step file uses.
_NAME_RE = re.compile(
    r'^[ \t]{4}name\s*=\s*["\']([^"\']+)["\']',
    re.MULTILINE,
)

# Module files to ignore: __init__.py + the legacy `fetch_issue.py`
# (kept on the allowlist when present).
_SKIP_NAMES = {"__init__.py"}


def _default_steps_dir() -> Path:
    """Resolve the steps directory.

    Order:
      1. $GAMEPLAN_STEPS_DIR (test override)
      2. `<this module's parent>/steps` (production layout)

    We resolve via the module's __file__ rather than a hard-coded
    relative path so the helper works correctly when gameplan is
    installed via wheel or editable install — `Path(__file__).parent`
    always points at the actual `gameplan/` package directory.
    """
    import os
    env = os.environ.get(_STEPS_DIR_ENV)
    if env:
        return Path(env)
    return Path(__file__).parent / "steps"


def discover_step_files(
    steps_dir: Path | None = None,
    *,
    parse_warnings: list[str] | None = None,
) -> set[str]:
    """Walk `steps_dir` for `name = "..."` declarations.

    Returns a set of declared step names (e.g. `{"do_attempt_fix",
    "do_notify"}`). Skips `__init__.py` and files where the regex
    finds nothing (e.g. malformed Python).

    `parse_warnings` (optional) is a list that the caller can inspect
    after the call to see which files were skipped and why. Useful
    for debugging without surfacing warnings in normal flow.

    Issue #204: a step file on disk that's not imported into
    `__init__.py` never registers. The runner raises "step not
    registered" at parse-time when the operator tries to run a plan
    using that step. This function lets the doctor detect the gap
    early.
    """
    steps_dir = steps_dir or _default_steps_dir()
    declared: set[str] = set()
    if not steps_dir.is_dir():
        if parse_warnings is not None:
            parse_warnings.append(f"steps dir not found: {steps_dir}")
        return declared

    for entry in sorted(steps_dir.iterdir()):
        if not entry.is_file():
            continue
        if entry.name in _SKIP_NAMES:
            continue
        if entry.suffix != ".py":
            continue
        try:
            text = entry.read_text(encoding="utf-8")
        except OSError as e:
            if parse_warnings is not None:
                parse_warnings.append(f"{entry.name}: read failed: {e}")
            continue
        for match in _NAME_RE.finditer(text):
            declared.add(match.group(1))
    return declared


def find_unregistered_steps(
    steps_dir: Path | None = None,
) -> tuple[set[str], set[str]]:
    """Return (declared, unregistered) step names.

    `declared` = names parsed from step files on disk.
    `unregistered` = names in `declared` but not in `all_step_names()`.

    Side effect: imports `gameplan.steps` so the @step decorators
    fire and populate the registry. This is the same import the
    runner does at startup, so the discovery sees the same state
    the runner will see. Without this side effect, a fresh
    subprocess (e.g. `gameplan doctor` launched from a shell) would
    report every step as unregistered because nothing has imported
    any step module yet.
    """
    # Import side effect: triggers @step registration on every
    # step module reachable from gameplan.steps.__init__.
    import gameplan.steps  # noqa: F401
    from gameplan.step import all_step_names

    declared = discover_step_files(steps_dir)
    registered = set(all_step_names())
    return declared, declared - registered


def measure_discovery_latency_ms(steps_dir: Path | None = None) -> float:
    """Return wall-clock milliseconds for `discover_step_files`.

    Used by the latency assertion in `tests/test_doctor.py` (per
    spec requirement "Discovery is fast" — must complete in
    <100ms for a 30-file tree).
    """
    t0 = time.monotonic()
    discover_step_files(steps_dir)
    return (time.monotonic() - t0) * 1000.0
