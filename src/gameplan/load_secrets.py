"""load_secrets — load OPENROUTER_API_KEY (and other secrets) into os.environ.

Gameplan v1 needs to find:
- OPENROUTER_API_KEY (openrouter fallback + validator)
- GH_PAT or `gh` CLI auth (already covered by gh CLI; nothing to load)

The legacy orchestrator auto-loads `.env.secrets`. Gameplan v1
mirrors that behavior: on first CLI invocation, walk the env-chain
(`~/.env.secrets`, `~/.gameplan/.env.secrets`, `<project>/.env.secrets`)
and load any unset keys from the first file that contains them.

Rationale: hermes itself loads `~/.hermes/.env` (legacy). Gameplan
additive — it DOES NOT clobber keys that are already set; it only
fills in missing ones.
"""

from __future__ import annotations

import os
import re
from pathlib import Path


ENV_CHAIN = [
    Path("~/.env.secrets").expanduser(),
    Path("~/.gameplan/.env.secrets").expanduser(),
    Path(".env.secrets").resolve(),
]


def _is_valid_env_var_name(name: str) -> bool:
    """POSIX env var name: [A-Za-z_][A-Za-z0-9_]*"""
    return bool(re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name))


def _strip_inline_comment(value: str) -> str:
    """Strip ' # comment' but not '#' inside quotes."""
    in_quote: str | None = None
    for i, c in enumerate(value):
        if in_quote:
            if c == in_quote:
                in_quote = None
        else:
            if c in ('"', "'"):
                in_quote = c
            elif c == "#" and i > 0 and value[i - 1].isspace():
                return value[:i].rstrip()
    return value


def _parse_env_line(line: str) -> tuple[str, str] | None:
    """Parse one .env line, handling inline comments and `export` prefix."""
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    # Strip optional `export ` prefix
    if line.startswith("export "):
        line = line[len("export "):].lstrip()
    # Split on first `=`
    if "=" not in line:
        return None
    key, _, value = line.partition("=")
    key = key.strip()
    if not key or not _is_valid_env_var_name(key):
        return None
    # Strip inline comments (but not inside quotes)
    value = _strip_inline_comment(value)
    # Strip surrounding quotes
    value = value.strip()
    if (value.startswith('"') and value.endswith('"')) or \
       (value.startswith("'") and value.endswith("'")):
        value = value[1:-1]
    return (key, value)


def load_once(verbose: bool = False) -> list[str]:
    """Walk env-chain, fill unset keys from the first file that has them.

    Idempotent: already-set env vars are NEVER overwritten. Print the
    list of keys that were newly loaded if verbose=True. Returns the
    list of loaded key names.
    """
    loaded: list[str] = []
    seen: set[str] = set()
    for env_path in ENV_CHAIN:
        if not env_path.exists():
            continue
        with open(env_path) as f:
            for raw in f:
                result = _parse_env_line(raw)
                if result is None:
                    continue
                key, value = result
                if key in seen:
                    continue
                seen.add(key)
                if key not in os.environ:
                    os.environ[key] = value
                    loaded.append(key)
                    if verbose:
                        print(f"loaded {key} from {env_path}")
                else:
                    if verbose:
                        print(f"kept existing {key} (not overwriting)")
    return loaded
