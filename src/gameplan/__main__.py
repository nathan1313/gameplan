"""Entry point for `python -m gameplan ...` invocations.

Forwards to `cli.main()` so the argparse surface is identical whether
the operator runs `gameplan` (installed entry point) or
`python -m gameplan` (developer / worktree fallback).
"""

from __future__ import annotations

import sys

from gameplan.cli import main

if __name__ == "__main__":
    sys.exit(main())