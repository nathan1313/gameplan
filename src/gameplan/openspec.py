"""Thin Python wrapper around the vendored `@fission-ai/openspec` CLI.

This is the Python CLI surface that mirrors the Tauri commands in
`v2/src-tauri/src/openspec.rs`. The vendored bin lives at
`<repo>/v2/node_modules/.bin/openspec` (pnpm shim) with the real entry
at `<repo>/v2/node_modules/@fission-ai/openspec/bin/openspec.js`. We
resolve at every call (not once at import) so `OPENSPEC_BIN` overrides
take effect mid-session, mirroring the Rust side.

Design notes
------------

* Resolution order, identical to `openspec.rs::resolve_openspec_bin`:
    1. `$OPENSPEC_BIN` if it points at a file (test override).
    2. `<module-dir>/../../v2/node_modules/.bin/openspec` (pnpm shim).
    3. `<module-dir>/../../v2/node_modules/@fission-ai/openspec/bin/openspec.js`
       (direct entry — the .js the bin shim points to).
* `subprocess.run` is called with the bin as the program; argv is the
  list of openspec CLI args (no `--json` is appended automatically — the
  caller passes whatever flags the subcommand wants, matching the
  Rust `run_openspec` default of adding `--json`).
* Errors:
    - spawn failure -> RuntimeError with the OSError verbatim
    - non-zero exit -> prints stderr (ANSI-stripped) and exits 1
    - On success, returns the raw stdout. Callers that want JSON parse
      it themselves.
* `OPENSPEC_TELEMETRY=0` is set on every call so the first-run telemetry
  banner never pollutes stdout (matches the Rust side).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

# Marker used in tests to identify stub binaries — stripped from
# stderr before printing so a real bin never produces it.
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _module_root() -> Path:
    """`src/gameplan/openspec.py` -> `src/gameplan/` -> `src/` -> repo root.

    The openspec bin candidates are relative to the repo root
    (v2/node_modules/.bin/openspec), so we walk three parents up from
    this file. This matches what `v2/src-tauri/src/openspec.rs` does
    via `CARGO_MANIFEST_DIR` (v2/src-tauri -> repo root is two parents
    up; for Python it's three because we live at src/gameplan/openspec.py
    rather than src-tauri/openspec.rs).
    """
    return Path(__file__).resolve().parent.parent.parent


def _candidate_paths() -> list[Path]:
    """Bin candidates in resolution order (first existing wins)."""
    root = _module_root()
    return [
        root / "v2" / "node_modules" / ".bin" / "openspec",
        root / "v2" / "node_modules" / "@fission-ai" / "openspec" / "bin" / "openspec.js",
    ]


def resolve_openspec_bin() -> Path:
    """Resolve the vendored openspec bin path.

    Mirrors `v2/src-tauri/src/openspec.rs::resolve_openspec_bin`:

      1. `$OPENSPEC_BIN` if it points at a file (test override).
      2. `<repo>/v2/node_modules/.bin/openspec` (pnpm shim).
      3. `<repo>/v2/node_modules/@fission-ai/openspec/bin/openspec.js`.

    Raises FileNotFoundError on miss. Called on every subcommand
    invocation (NOT cached at import) so `$OPENSPEC_BIN` overrides
    take effect mid-session — important for tests that swap the
    bin path between calls.
    """
    override = os.environ.get("OPENSPEC_BIN", "").strip()
    if override:
        p = Path(override).expanduser()
        if not p.is_file():
            raise FileNotFoundError(
                f"OPENSPEC_BIN={p} is not a file"
            )
        return p
    for cand in _candidate_paths():
        if cand.is_file():
            return cand
    searched = ", ".join(str(p) for p in _candidate_paths())
    raise FileNotFoundError(
        f"vendored openspec bin not found (tried: {searched}); "
        f"set OPENSPEC_BIN=<path> to override"
    )


def _strip_ansi(s: str) -> str:
    return ANSI_RE.sub("", s)


def _run(bin_path: Path, args: Sequence[str], cwd: Path) -> subprocess.CompletedProcess:
    """Spawn the vendored bin with `args`, cwd=`cwd`. Always sets
    `OPENSPEC_TELEMETRY=0` so the first-run banner never pollutes stdout.
    Returns the CompletedProcess; callers decide how to render the result.
    """
    env = os.environ.copy()
    env["OPENSPEC_TELEMETRY"] = "0"
    return subprocess.run(
        [str(bin_path), *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
    )


def _check_ok(cp: subprocess.CompletedProcess, bin_path: Path, args: Sequence[str]) -> str:
    """Return stdout if exit code was 0; otherwise raise RuntimeError with
    the stderr verbatim (after ANSI strip) and the bin + args for context.
    """
    if cp.returncode == 0:
        return cp.stdout
    err = _strip_ansi(cp.stderr or "").rstrip()
    pretty_args = " ".join(args)
    raise RuntimeError(
        f"openspec exited {cp.returncode}: {err or '(no stderr)'}\n"
        f"  command: {bin_path} {pretty_args}"
    )


def _validate_change_name(name: str) -> None:
    """Reject names that contain '/' or '..' so a caller can't traverse
    out of `<project>/openspec/changes/`. Mirrors the Rust
    `openspec_new_change_at` guard.
    """
    if not name or "/" in name or ".." in name:
        raise ValueError(f"invalid change name: {name!r}")


def _validate_artifact_path(p: str) -> None:
    """Reject empty / absolute / traversal paths. Mirrors the Rust
    `openspec_write_artifact_at` guard."""
    if not p:
        raise ValueError("invalid artifact path: empty")
    if p.startswith("/") or p.startswith("\\"):
        raise ValueError(f"invalid artifact path (absolute): {p!r}")
    if ".." in Path(p).parts:
        raise ValueError(f"invalid artifact path (traversal): {p!r}")


class OpenspecCli:
    """One instance = one vendored openspec bin + one project root.

    Construct with the project root (the directory whose openspec/
    subdir the commands will run against). Methods are thin wrappers
    around the bin that translate the CLI's stdout/stderr into Python
    primitives the CLI layer can render.

    Errors:
      * FileNotFoundError if the bin can't be resolved.
      * RuntimeError if the bin exits non-zero.
      * ValueError if a change name or artifact path is invalid.

    The class does NOT capture stdout — methods either return it as a
    string, parse it as JSON and return a dict/list, or print it. The
    caller (`cmd_openspec`) decides which rendering fits.
    """

    def __init__(self, project_root: Path | str):
        self.root = Path(project_root).expanduser().resolve()

    # ---- introspection ----

    def bin_path(self) -> Path:
        """Return the resolved bin path. Cheap; uses $OPENSPEC_BIN if set."""
        return resolve_openspec_bin()

    # ---- low-level ----

    def _run(self, args: Sequence[str]) -> str:
        """Run the bin with `args` against `self.root`. Return stdout;
        raise RuntimeError on non-zero exit."""
        bin_path = self.bin_path()
        cp = _run(bin_path, args, self.root)
        return _check_ok(cp, bin_path, args)

    def _run_json(self, args: Sequence[str]) -> Any:
        """Run the bin, parse stdout as JSON, return parsed value. On a
        JSON-parse error, return the raw stdout string (some commands
        print a human message even with --json)."""
        raw = self._run(args)
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw

    # ---- subcommands ----

    def init(self, extra_args: Sequence[str] = ()) -> str:
        """`openspec init [path]` — initialize openspec at the project root.

        `extra_args` is forwarded (e.g. ["--tools", "hermes",
        "--no-animation", "--force"]). Returns raw stdout.
        """
        return self._run(["init", str(self.root), *extra_args])

    def list_changes(
        self, json_output: bool = True, extra_args: Sequence[str] = ()
    ) -> Any:
        """`openspec list [--json]` — list active changes.

        Returns the parsed JSON dict (with a `changes` array) when
        `json_output=True` (the default); otherwise returns raw text.
        """
        args: list[str] = ["list"]
        if json_output and "--json" not in extra_args:
            args.append("--json")
        args.extend(extra_args)
        raw = self._run(args)
        if json_output:
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                return raw
        return raw

    def list_specs(self) -> Any:
        """`openspec list --specs --json` — long-lived capability catalog."""
        return self._run_json(["list", "--specs", "--json"])

    def new_change(
        self,
        name: str,
        description: str | None = None,
        goal: str | None = None,
    ) -> Any:
        """`openspec new change <name> [--description ... --goal ...] --json`.

        Returns parsed JSON (a small dict like {"changeName": ...,
        "artifactPaths": [...]}). Raises ValueError on a bad name.
        """
        _validate_change_name(name)
        args: list[str] = ["new", "change", name, "--json"]
        if description:
            args.extend(["--description", description])
        if goal:
            args.extend(["--goal", goal])
        return self._run_json(args)

    def instructions(self, artifact: str, change: str) -> Any:
        """`openspec instructions <artifact> --change <change> --json`.

        Returns the enriched instruction payload (template body, output
        path, deps). Used by `new_change_scaffolded` to materialize the
        empty artifact files after `openspec new change` creates the dir.
        """
        _validate_change_name(change)
        return self._run_json(["instructions", artifact, "--change", change, "--json"])

    def validate(self, target: str = "--all") -> Any:
        """`openspec validate <name>|--all --json`.

        `target` is the positional item name (e.g. "my-change") or
        "--all" (the default). Returns parsed JSON.
        """
        if target != "--all":
            _validate_change_name(target)
        return self._run_json(["validate", target, "--json"])

    def archive(self, change: str) -> Any:
        """`openspec archive <name> --yes --json`. Raises on a bad name."""
        _validate_change_name(change)
        return self._run_json(["archive", change, "--yes", "--json"])

    def show(self, name: str, item_type: str | None = None) -> Any:
        """`openspec show <name> [--json] [--type change|spec]`.

        Returns parsed JSON; the bin decides whether `name` is a change
        or spec unless `--type` disambiguates.
        """
        _validate_change_name(name)
        args = ["show", name, "--json"]
        if item_type:
            args.extend(["--type", item_type])
        return self._run_json(args)

    def write(
        self,
        change: str,
        artifact_path: str,
        contents: str,
    ) -> str:
        """Write `contents` to `<root>/openspec/changes/<change>/<artifact_path>`.

        This does NOT call the bin — the bin has no `write` command; we
        mirror the Rust `openspec_write_artifact` Tauri command (a pure
        filesystem write that refuses traversal). Returns the absolute
        path written.

        Raises ValueError on a bad change name or artifact path.
        """
        _validate_change_name(change)
        _validate_artifact_path(artifact_path)
        full = self.root / "openspec" / "changes" / change / artifact_path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(contents)
        return str(full)

    # ---- composite ----

    def new_change_scaffolded(
        self,
        name: str,
        description: str | None = None,
        goal: str | None = None,
    ) -> dict[str, Any]:
        """Run `new change` then materialize the empty artifact files
        (proposal, design, tasks, specs/<cap>/spec.md) with the bin's
        template content via `openspec instructions <artifact>`.

        Returns a dict with keys `change`, `artifact_paths` (list of
        written paths), and `instructions` (the raw instructions
        payloads keyed by artifact id). On failure leaves the dir
        created by `new change` in place so the operator can debug.
        """
        change_result = self.new_change(name, description=description, goal=goal)
        written: list[str] = []
        instructions: dict[str, Any] = {}
        # The bin's `instructions <artifact> --change <name> --json`
        # returns one entry per artifact (proposal, design, tasks, specs).
        # For each, the response includes the template body so we can
        # pre-fill the file. This is what the Rust
        # `openspec_instructions` command returns and the React
        # editor consumes.
        for artifact in ("proposal", "design", "tasks"):
            payload = self.instructions(artifact, name)
            instructions[artifact] = payload
            # The bin's payload shape is `{ "<artifact>": { "template": "<body>",
            # "outputPath": "proposal.md", ... } }` or a flat dict with
            # `template` / `outputPath` at the top — be tolerant.
            entry = payload.get(artifact, payload) if isinstance(payload, dict) else {}
            template = entry.get("template") if isinstance(entry, dict) else None
            output = entry.get("outputPath") if isinstance(entry, dict) else None
            if template is None or output is None:
                # Fall back: write a one-line placeholder so the file
                # exists; the editor can overwrite.
                template = f"# {artifact}\n\n_placeholder — fill via `gameplan openspec write {name} {artifact}.md -`_"
                output = f"{artifact}.md"
            path = self.write(name, output, template)
            written.append(path)
        return {
            "change": change_result,
            "artifact_paths": written,
            "instructions": instructions,
        }


# ---- module-level helpers used by cli.py ----

def format_two_column(rows: Sequence[tuple[str, str]], headers: tuple[str, str]) -> str:
    """Render `rows` as a 2-column text table with `headers`. Tab between
    columns; pad the first column to the widest name. Used by
    `cmd_openspec list --specs`.
    """
    if not rows:
        return ""
    width = max(len(headers[0]), max(len(r[0]) for r in rows))
    lines = [f"{headers[0].ljust(width)}\t{headers[1]}"]
    lines.append(f"{'-' * width}\t{'-' * len(headers[1])}")
    for k, v in rows:
        lines.append(f"{k.ljust(width)}\t{v}")
    return "\n".join(lines)


def emit_json_or_raw(raw: str) -> None:
    """If `raw` parses as JSON, print the parsed value re-serialized (so
    dicts/lists render readably instead of with embedded escape chars).
    Otherwise print the raw text. Always to stdout.
    """
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        sys.stdout.write(raw)
        if not raw.endswith("\n"):
            sys.stdout.write("\n")
        return
    sys.stdout.write(json.dumps(parsed, indent=2))
    sys.stdout.write("\n")