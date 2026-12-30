"""Smoke test for `docs/getting-started.md` — issue #157.

Verifies:
1. The file exists.
2. It contains every command the doc references (so a doc-only
   change that drops a command fails CI).
3. Commands the doc mentions must actually exist on the CLI (#163 /
   L2 from QA: the prior version only grepped the doc for command
   strings, which let C2's "secrets wire" hang around for months
   even though the subcommand didn't exist).
4. The README links to it.
"""
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
DOC = REPO_ROOT / "docs" / "getting-started.md"
SRC = REPO_ROOT / "src"


def _python() -> str:
    venv = REPO_ROOT.parent / "venv" / "bin" / "python"
    if not venv.exists():
        venv = REPO_ROOT / "venv" / "bin" / "python"
    return str(venv) if venv.exists() else sys.executable


def _cli_help_known(env: dict[str, str]) -> set[str]:
    """Return the set of every top-level subcommand the CLI accepts.

    Runs `python -m gameplan.cli --help` and parses the line below
    `{quickstart,...}`. Cheap (~30ms) and stays correct as the CLI
    surface evolves — no hardcoded list to drift.
    """
    import os

    r = subprocess.run(
        [str(_python()), "-m", "gameplan.cli", "--help"],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(SRC)},
        timeout=30,
    )
    assert r.returncode == 0, r.stderr
    m = re.search(r"\{([^}]+)\}", r.stdout)
    assert m, f"could not find subcommand list in help output:\n{r.stdout}"
    return {token.strip() for token in m.group(1).split(",")}


@pytest.fixture(scope="module")
def doc_text() -> str:
    assert DOC.exists(), f"missing {DOC}"
    return DOC.read_text()


def test_doc_has_install_section(doc_text: str) -> None:
    assert "## 1. Install" in doc_text
    assert "git clone" in doc_text
    assert "pip install" in doc_text


def test_doc_has_quickstart_section(doc_text: str) -> None:
    assert "## 3. First run with `quickstart`" in doc_text
    assert "gameplan quickstart" in doc_text


def test_doc_has_dry_run_section(doc_text: str) -> None:
    assert "## 4. Dry-run" in doc_text
    assert "--dry-run" in doc_text


def test_doc_has_resume_section(doc_text: str) -> None:
    """The #148 resume feature must be documented."""
    assert "## 8. Resume" in doc_text
    assert "--continue-from" in doc_text


def test_doc_has_budget_section(doc_text: str) -> None:
    """The #147 budget cap must be documented."""
    assert "## 9. Cap your spend" in doc_text
    assert "--max-cost" in doc_text


def test_doc_has_watch_section(doc_text: str) -> None:
    """The #136 watch feature must be documented."""
    assert "## 6. Watch it live" in doc_text
    assert "watch" in doc_text.lower()
    # The exact command may render with backticks (`gameplan watch <id>`)
    # or plain (gameplan watch <id>). Test for either.
    assert "watch <run_id>" in doc_text or "watch <run-id>" in doc_text


def test_doc_has_doctor_section(doc_text: str) -> None:
    """The #153 doctor command (filed but not yet built) is referenced
    in the verify + when-you-need-help sections. If #153 ships, the
    doc already mentions it."""
    assert "gameplan doctor" in doc_text


def test_doc_has_migrations_mentioned(doc_text: str) -> None:
    """Schema migrations (#151) are mentioned in the upgrade section."""
    assert "migration" in doc_text.lower()


# ---------------------------------------------------------------------------
# #163 / QA-L2: doc-referenced top-level subcommands must actually exist.
# ---------------------------------------------------------------------------

# Whitelist of "fake" tokens that LOOK like subcommands but aren't:
# - `<thing>` placeholders (angle brackets are argparse convention)
# - `python` (the interpreter, not a gameplan subcommand)
# - shell-only commands (cd, ls, etc.)
_IGNORED = re.compile(
    r"^<[^>]+>$"
    r"|^(python|pip|pnpm|cargo|npm|brew|node|cp|cd|ls|rm|mv|cat|CLI|git)$"
)


def test_doc_referenced_subcommands_exist(doc_text: str) -> None:
    """Every top-level `gameplan <cmd>` form in the doc must resolve
    to a real subcommand. This is the regression guard for C2 — the
    doc used to mention `gameplan secrets wire` even though no such
    subcommand existed.

    Only checks the first positional subcommand after `gameplan`;
    deeper levels (e.g. `gameplan secrets check`, `gameplan state
    restore`) require extra parsing and aren't worth the flakiness.

    A "command-form" `gameplan <token>` must be preceded by a word
    boundary that is NOT a dot (so `gameplan.git` in a URL doesn't
    count), and followed by whitespace, backtick, paren, EOL, or
    EOS. `git`, `CLI`, etc. are ignored explicitly — they're real
    English / shell words that sometimes appear next to `gameplan`
    in prose.
    """
    cmds: set[str] = set()
    # Negative lookbehind: not preceded by `.` (catches `gameplan.git`
    # in https://github.com/.../gameplan.git). Positive lookahead:
    # followed by command-form separators.
    for m in re.finditer(
        r"(?<![.\w])gameplan\s+([a-zA-Z][\w-]*)(?=[\s`(\n]|$)", doc_text
    ):
        token = m.group(1)
        if _IGNORED.match(token):
            continue
        cmds.add(token)
    # If the doc stops mentioning any `gameplan …` commands, this
    # test is vacuous; require at least 5 to be safe.
    assert len(cmds) >= 5, f"only found {cmds!r} — is the doc empty?"

    known = _cli_help_known({})
    missing = cmds - known
    assert not missing, (
        f"getting-started.md mentions gameplan subcommands that do not "
        f"exist on the CLI: {sorted(missing)}. Either implement them "
        f"or remove the references."
    )


def test_readme_links_to_doc() -> None:
    readme = (REPO_ROOT / "README.md").read_text()
    assert "docs/getting-started.md" in readme
