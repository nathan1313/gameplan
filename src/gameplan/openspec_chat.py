"""CLI REPL for the openspec planning chat.

The GUI's `IssuePlanner` and this CLI REPL are two faces of the same
conversation. Both read and write one JSONL log:

    ~/.gameplan/planning-sessions/<owner>/<repo>/<issue>.jsonl

(Owned by `gameplan.planning_session`. The on-disk contract is
documented at the top of that module — append-only, one turn per line,
ISO-8601 UTC, lowercase role.)

This module is the read-and-write JOIN between the operator's terminal
and the GUI dashboard. It does NOT re-implement the LLM call path —
`run_hermes_chat` (in `gameplan.hermes`) is the canonical entry point
and is called exactly once per operator turn. The append order is
guaranteed:

    1. operator types a message → `user` row appended
    2. `run_hermes_chat` invoked with the rendered prompt
    3a. on success → `assistant` row appended (with `model` field)
    3b. on failure → no assistant row, REPL continues

Why that ordering matters: a crash between (1) and (3) leaves the
operator's question on disk but no answer. That's intentional — the
operator knows the model's reply was lost and can retry. The mirror
ordering (assistant-then-user) would be wrong: a crashed assistant
row would lie about what the model actually said.

Lifecycle on session open:

  - Fresh session (no JSONL yet): render the kickoff prompt from the
    GitHub issue body + (optional) openspec change, write it as the
    first `user` row, send to the model, write the `assistant` row.
    This matches `IssuePlanner`'s auto-kickoff behavior on first load.
  - Resumed session (any rows exist): print the prior transcript,
    skip the kickoff, wait for the operator's next message.

Empty input never reaches the model and never writes a row. `:q`,
EOF, and Ctrl-C all print a goodbye and return 0; none of them append
a row.

The `--model provider/slug` flag overrides the profile's
model_provider/model_id for THIS session only — we never write the
override back to the YAML. `--change-name N` seeds the `change_name`
field on every subsequent append so the GUI picks it up on reload.
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, TextIO

from gameplan.hermes import HermesResult, run_hermes_chat
from gameplan.planning_session import (
    Turn,
    append_turn,
    load_session,
    session_path,
)
from gameplan.profile import Profile


log = logging.getLogger(__name__)


# Repo-name resolution: the GUI's `ensureRepoCheckout` checks
# ~/dev/<repo>, ~/<repo>, ~/<repo>_repo in order. We mirror that
# order so the CLI lands on the same checkout the GUI is reading.
# The first argument is `repo` (owner/name) — we look at the bare
# `<name>` segment only; the owner is just for logging.
def _candidate_project_dirs(repo: str, home: Path | None = None) -> list[Path]:
    """Return candidate project_dir paths for `repo`, in priority order.

    Mirrors the GUI's `ensureRepoCheckout` search order. Each candidate
    is `~`-expanded but never resolved against the filesystem —
    callers test `.exists()` to pick the first hit. The full list is
    also returned so the CLI can surface it when no candidate exists.
    """
    base = home if home is not None else Path.home()
    repo_name = repo.split("/", 1)[-1]
    return [
        base / "dev" / repo_name,
        base / repo_name,
        base / f"{repo_name}_repo",
    ]


def resolve_project_dir(repo: str, cwd_arg: str | None = None) -> Path:
    """Pick the project_dir for `repo`.

    Priority:
      1. `cwd_arg` (the `--cwd` flag) — already an absolute path the
         operator picked.
      2. First existing path from `_candidate_project_dirs(repo)`.

    Raises FileNotFoundError with all candidates listed when nothing
    matches. The CLI handler catches this and exits 2 (a clean
    configuration error, not a bug).
    """
    if cwd_arg:
        p = Path(cwd_arg).expanduser()
        if not p.is_dir():
            raise FileNotFoundError(f"--cwd {p} is not a directory")
        return p
    candidates = _candidate_project_dirs(repo)
    for c in candidates:
        if c.is_dir():
            return c
    lines = "\n".join(f"  - {c}" for c in candidates)
    raise FileNotFoundError(
        f"no project_dir found for {repo!r}. Pass --cwd PATH or clone "
        f"the repo into one of:\n{lines}"
    )


def render_kickoff_prompt(
    issue: dict[str, Any],
    repo: str,
    openspec_context: str = "",
) -> str:
    """Build the kickoff message body — the first user row in a
    fresh session.

    Mirrors the GUI's `kickoffMessage(issue, repo)` in
    `v2/src/routes/IssuePlanner.tsx`. We embed `openspec_context`
    (the rendered change artifacts) so the model sees the existing
    plan when the operator is resuming after partial planning.
    Empty when no change directory exists.
    """
    number = issue.get("number", "?")
    title = issue.get("title", "(untitled)")
    body = issue.get("body") or ""
    parts = [
        f"Issue #{number}: {title}",
        f"Repo: {repo}",
        "",
        body,
    ]
    if openspec_context:
        parts.extend(["", openspec_context])
    parts.extend([
        "",
        "Drive the openspec planning process for this issue. Start by "
        "asking me the most important clarifying questions (scope, "
        "acceptance criteria, edge cases) — a few at a time, not all "
        "at once. As answers land, propose the change structure and "
        "draft each artifact (proposal, specs, design, tasks) as "
        "tagged blocks when we agree on it. Do as much of the "
        "drafting as you can from the ticket alone before asking me "
        "anything.",
    ])
    return "\n".join(parts).strip()


@dataclass
class ChatSession:
    """One operator-vs-model conversation about a single issue.

    `profile` is the base profile (model + system prompt + budget).
    `model_override` is `(provider, slug)` if `--model` was passed;
    we apply it as a runtime-only patch, never writing it back to
    the profile YAML. `change_name` is the value to stamp on every
    append after this point; the GUI's IssuePlanner reads it back
    on reload so the operator sees a stable change name across
    surfaces.

    `cwd` is the working directory for hermes chat (the repo
    checkout). `stdin`/`stdout` are injectable so tests can drive
    the loop with synthetic input.
    """

    repo: str
    issue: int
    profile: Profile
    cwd: Optional[Path] = None
    model_override: Optional[tuple[str, str]] = None
    change_name: Optional[str] = None
    max_turns: int = 0  # 0 = unbounded
    stdin: TextIO = field(default_factory=lambda: sys.stdin)
    stdout: TextIO = field(default_factory=lambda: sys.stdout)
    # In-memory cache of the loaded history. Populated by load_history();
    # appended to after every successful turn. The on-disk JSONL is the
    # source of truth — this is just for printing the past transcript.
    history: list[Turn] = field(default_factory=list)

    # --- helpers --------------------------------------------------------

    def effective_model(self) -> tuple[str, str]:
        """`(provider, slug)` for this session, honoring `--model`."""
        if self.model_override is not None:
            return self.model_override
        return (self.profile.model_provider, self.profile.model_id)

    def effective_profile(self) -> Profile:
        """Profile with the model override applied (if any).

        We copy the dataclass so we never mutate the operator's
        loaded YAML. hermes.py reads `model_provider` / `model_id`
        off this object, so a shallow copy is enough.
        """
        if self.model_override is None:
            return self.profile
        provider, model_id = self.model_override
        from dataclasses import replace as _dc_replace
        return _dc_replace(
            self.profile,
            model_provider=provider,
            model_id=model_id,
        )

    def load_history(self) -> list[Turn]:
        """Read the JSONL log; populate `self.history`. Returns it."""
        self.history = load_session(self.repo, self.issue)
        return self.history

    def print_history(self) -> None:
        """Render the loaded transcript to stdout (read-only)."""
        if not self.history:
            return
        for t in self.history:
            self._render_turn(t)

    def _render_turn(self, t: Turn) -> None:
        """Print one turn with role tag + body."""
        tag = {
            "user": "you",
            "assistant": "model",
            "system": "system",
        }.get(t.role, t.role)
        meta = ""
        if t.model:
            meta = f" [{t.model}]"
        self.stdout.write(f"\n[{tag}{meta}]\n")
        self.stdout.write(t.text.rstrip() + "\n")

    # --- loop -----------------------------------------------------------

    def loop(self) -> int:
        """Drive the REPL. Returns the process exit code (0 on clean quit)."""
        self.load_history()
        self.print_history()

        # Fresh session: send the kickoff to the model. Mirrors the GUI's
        # auto-kickoff on first paint. We do NOT send a kickoff on a
        # resumed session — the operator comes back to a chat that
        # already knows what was discussed.
        if not self.history:
            kickoff = self._build_kickoff()
            if kickoff is None:
                # We couldn't fetch the issue body. Tell the operator and
                # skip the kickoff; they can type their first message
                # and the conversation starts from scratch.
                self.stdout.write(
                    "\nwarning: could not fetch the issue body from "
                    "GitHub; starting with no kickoff. Type your first "
                    "message below.\n"
                )
            else:
                self._send_one_turn(kickoff, kind="kickoff")

        return self._prompt_loop()

    def _build_kickoff(self) -> Optional[str]:
        """Fetch the issue body + openspec context and render the
        kickoff prompt. Returns None on GitHub failure.
        """
        try:
            from gameplan.gh_ops import get_issue as _get_issue
            issue = _get_issue(self.repo, int(self.issue))
        except Exception as e:
            print(f"warning: get_issue failed: {e}", file=sys.stderr)
            return None
        openspec_ctx = ""
        if self.cwd is not None:
            try:
                from gameplan.steps.fetch_issue import (
                    load_openspec_context as _load_ctx,
                )
                openspec_ctx = _load_ctx(str(self.cwd), int(self.issue))
            except (ImportError, ModuleNotFoundError):
                # Optional dependency not available; chat still works without context
                log.debug("load_openspec_context not available; skipping context injection")
            except (OSError, ValueError) as e:
                # Network/file error loading context; surface as warning
                log.warning(f"Could not load openspec context for {self.cwd}#{self.issue}: {e}")
            # DO NOT catch TypeError, AttributeError, etc. — let those propagate as bugs.
        return render_kickoff_prompt(issue, self.repo, openspec_ctx)

    def _prompt_loop(self) -> int:
        """Main read-eval-print loop. Returns 0 on clean quit."""
        # readline for line editing/history; graceful fallback if missing.
        try:
            import readline  # noqa: F401  (presence check)
            readline.set_startup_hook(None)
            readline.parse_and_bind("tab: complete")
        except ImportError:
            pass

        prompt = "\n> "
        turns_done = 0
        while True:
            if self.max_turns and turns_done >= self.max_turns:
                self.stdout.write(
                    f"\n(max-turns={self.max_turns} reached; exiting.)\n"
                )
                return 0
            try:
                line = self._read_line(prompt)
            except EOFError:
                self.stdout.write("\n(goodbye)\n")
                return 0
            except KeyboardInterrupt:
                # Ctrl-C on an empty line: treat as "exit cleanly".
                # The operator can also Ctrl-D for the same effect.
                self.stdout.write("\n(goodbye — Ctrl-C)\n")
                return 0

            text = line.strip()
            if not text:
                continue  # empty input: just re-prompt, never call LLM
            if text in {":q", ":quit", ":exit"}:
                self.stdout.write("(goodbye)\n")
                return 0

            self._send_one_turn(text, kind="user")
            turns_done += 1

    def _read_line(self, prompt: str) -> str:
        """Read one line of operator input.

        Default uses `builtins.input` so readline/edit shortcuts work
        (and `input` handles writing the prompt itself). Tests swap in
        a custom `stdin` (anything with a `readline()` method); in that
        case we have to write the prompt ourselves because nothing
        else will.
        """
        if self.stdin is not sys.stdin:
            self.stdout.write(prompt)
            self.stdout.flush()
            line = self.stdin.readline()
            if not line:
                # readline() returns "" on EOF — propagate as EOFError
                # so the loop's existing handling kicks in.
                raise EOFError
            return line
        return input(prompt)

    def _send_one_turn(self, text: str, *, kind: str) -> None:
        """Append user row, call hermes, append assistant row on success.

        Append order is guaranteed:
          1. user row (BEFORE the model call)
          2. hermes chat
          3a. on success → assistant row (model populated)
          3b. on failure → no assistant row, REPL continues

        `kind` is "kickoff" or "user" — purely a log decoration for
        debugging. The on-disk row is always role="user".
        """
        # 1. user row, ALWAYS.
        user_turn = append_turn(
            self.repo, self.issue, "user", text,
            change_name=self.change_name,
        )

        # 2. the model call.
        prompt = (
            f"[SYSTEM]\n{self.profile.system_prompt}\n[/SYSTEM]\n\n{text}\n"
            if self.profile.system_prompt
            else text
        )
        try:
            result = run_hermes_chat(
                self.effective_profile(),
                prompt,
                cwd=self.cwd,
            )
        except Exception as e:
            # infra crash — user row stays, no assistant row.
            self.stdout.write(
                f"\n[error] hermes call crashed: {e}\n"
                f"(your message was saved; the model's reply was lost. "
                f"Type your next message to continue.)\n"
            )
            return

        # 3a. success path
        if result.error:
            # hermes returned an error envelope (no exception, but
            # outcome was an error). Same contract: user row stays,
            # no assistant row.
            self.stdout.write(
                f"\n[error] hermes: {result.error}\n"
                f"{result.summary}\n"
                f"(your message was saved; the model's reply was lost. "
                f"Type your next message to continue.)\n"
            )
            return

        assistant_text = (result.summary or "").strip()
        if not assistant_text:
            # Empty model response is also a no-assistant-row case.
            self.stdout.write(
                "\n[warning] model returned no text; nothing to log.\n"
            )
            return

        provider, model_id = self.effective_model()
        assistant_turn = append_turn(
            self.repo, self.issue, "assistant", assistant_text,
            model=f"{provider}/{model_id}",
            change_name=self.change_name,
        )

        # Reflect the just-appended rows in the in-memory history so the
        # next iteration's print_history (if we ever need it) sees them.
        self.history.extend([user_turn, assistant_turn])

        # Pretty-print the model's reply (same shape as a hydrated
        # transcript row).
        self._render_turn(assistant_turn)


def cmd_openspec_chat(args: argparse.Namespace) -> int:
    """argparse handler for `gameplan openspec chat`.

    Resolves the profile (default: `default` if present, else first
    alphabetical), applies the `--model` override (if any), resolves
    the project_dir (or honors `--cwd`), and runs the REPL. Errors
    at config time exit 2; the REPL itself returns 0 on clean quit
    and 1 on uncaught REPL errors (which shouldn't happen, but the
    shell wants a non-zero in that case).
    """
    from gameplan.profile_loader import ProfileLoader, ProfileNotFound

    profiles_dir = Path(args.profiles_dir).expanduser()
    loader = ProfileLoader(profiles_dir)
    profile_name = _resolve_profile_name(args.profile, loader)
    try:
        profile = loader.load(profile_name)
    except ProfileNotFound as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    model_override: Optional[tuple[str, str]] = None
    if getattr(args, "model", None):
        if "/" not in args.model:
            print(
                f"error: --model must be provider/slug (got {args.model!r})",
                file=sys.stderr,
            )
            return 2
        provider, model_id = args.model.split("/", 1)
        model_override = (provider, model_id)

    try:
        cwd = resolve_project_dir(args.repo, args.cwd)
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    try:
        issue_number = int(args.issue)
    except (TypeError, ValueError):
        print(f"error: issue must be an integer (got {args.issue!r})",
              file=sys.stderr)
        return 2

    session = ChatSession(
        repo=args.repo,
        issue=issue_number,
        profile=profile,
        cwd=cwd,
        model_override=model_override,
        change_name=getattr(args, "change_name", None) or None,
        max_turns=int(getattr(args, "max_turns", 0) or 0),
    )

    # Tell the operator where the session lives — they need it to find
    # the JSONL if they want to inspect or back it up.
    try:
        path = session_path(args.repo, issue_number)
        print(f"(session log: {path})", file=sys.stderr)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    try:
        return session.loop()
    except Exception as e:
        # Last-resort safety net — the inner loop catches its own
        # exceptions, so reaching here means a programmer error.
        print(f"fatal: {e}", file=sys.stderr)
        return 1


def _resolve_profile_name(
    requested: Optional[str],
    loader: Any,
) -> str:
    """Pick the profile name: explicit `--profile NAME`, else `default`,
    else the first alphabetical name in the profiles dir.
    """
    if requested:
        return requested
    names = loader.list_names()
    if not names:
        raise FileNotFoundError(
            f"no profiles found in {loader.profiles_dir}. "
            f"Create ~/.gameplan/profiles/<name>.yaml first."
        )
    if "default" in names:
        return "default"
    return names[0]


__all__ = [
    "ChatSession",
    "cmd_openspec_chat",
    "render_kickoff_prompt",
    "resolve_project_dir",
]
