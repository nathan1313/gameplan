"""Loader for the example pipelines shipped with the wheel.

The example YAMLs live in `examples/pipelines/` at the repo root.
For wheel installs, they're placed under `<site-packages>/../share/gameplan/examples/pipelines/`
by setuptools' `data-files` directive (see pyproject.toml).

This module exposes a single helper:

  examples_dir() -> Path
    Returns the directory containing the shipped example pipelines.
    Order of resolution:
    1. <repo_root>/examples/pipelines/  (when running from a source checkout)
    2. <site-packages>/share/gameplan/examples/pipelines/  (wheel install)
    3. ~/.gameplan/examples/pipelines/  (when the operator has copied
       them locally for customization; takes precedence over #1/#2)

The first existing directory wins. If none exist, raises
FileNotFoundError with a clear message — the operator should re-install
or copy the examples manually.
"""

from __future__ import annotations

from pathlib import Path


_EXAMPLES_REL = Path("examples") / "pipelines"


def examples_dir() -> Path:
    """Resolve the directory containing the shipped example pipelines.

    Resolution order (first existing wins):
      1. REPO_ROOT/examples/pipelines/         — source checkout
      2. <site-packages>/share/gameplan/examples/pipelines/  — wheel
      3. ~/.gameplan/examples/pipelines/       — operator-local copy

    Raises FileNotFoundError when no candidate exists.
    """
    candidates = [_repo_examples(), _wheel_examples(), _local_examples()]
    for c in candidates:
        if c is not None and c.is_dir():
            return c
    raise FileNotFoundError(
        "No examples/pipelines directory found. Tried:\n  "
        + "\n  ".join(str(c) for c in candidates if c is not None)
        + "\nRe-install the wheel or copy examples/pipelines/ from the source repo."
    )


def _repo_examples() -> Path:
    """Repo-root examples/pipelines/, when running from a source checkout."""
    # `src/gameplan/examples_loader.py` -> `src/gameplan/` -> `src/` -> repo root
    return Path(__file__).resolve().parent.parent.parent / _EXAMPLES_REL


def _wheel_examples() -> Path:
    """Wheel install: <prefix>/share/gameplan/examples/pipelines/.

    setuptools' `data-files` directive places files under
    `<prefix>/share/gameplan/...` — the sys.prefix (the venv root
    for venv installs, `/usr/local` for system-wide). We compute
    sys.prefix at call time, fall back to walking up from this
    file looking for a `share/` sibling.

    The earlier design looked under `<site-packages>/share/...`,
    which is wrong: data-files go to <prefix>/share, not next to
    the .pth file or site-packages. The 0.3.0 release was the
    first to ship examples and the original probe missed them.
    """
    import sys as _sys
    candidates: list[Path] = [
        Path(_sys.prefix) / "share" / "gameplan" / _EXAMPLES_REL,
        Path(_sys.base_prefix) / "share" / "gameplan" / _EXAMPLES_REL,
    ]
    # Fallback: walk up from this file looking for a `share/` sibling.
    for p in Path(__file__).resolve().parents:
        share = p / "share" / "gameplan" / _EXAMPLES_REL
        candidates.append(share)
        # Stop walking once we hit the venv root (parent contains pyvenv.cfg)
        # or after 5 levels — the prefix can't be deeper than that.
        if (p.parent / "pyvenv.cfg").exists() or len(p.parts) < 4:
            break
    for c in candidates:
        if c.is_dir():
            return c
    return None  # type: ignore[return-value]


def _local_examples() -> Path:
    """Operator-local copy at ~/.gameplan/examples/pipelines/."""
    return Path("~/.gameplan/examples/pipelines").expanduser()


def list_example_names() -> list[str]:
    """Sorted list of example plan names (without .yaml extension).

    Used by `gameplan plan examples` (if added) and by docs to
    enumerate the catalog.
    """
    d = examples_dir()
    return sorted(p.stem for p in d.glob("*.yaml"))
