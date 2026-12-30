"""Tests for gameplan.core.worktree.

The Worktree class is a thin subprocess wrapper around
`git worktree add/remove`. Per epic #1 AC #5, it must support the
create/use/remove cycle: create the worktree dir, write a file
on a fresh branch, commit, then remove. The class' API takes
project_dir, ticket_id, run_id, and a path. We exercise the full
cycle against a real git repo (no mocks — mocking subprocess would
test nothing).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from gameplan.core.worktree import Worktree


def _init_git_repo(path: Path) -> None:
    """Initialize a git repo at <path> with a 'main' branch and one commit.

    The commit gives git worktree add a valid base to fork from.
    """
    subprocess.run(["git", "init", "-b", "main", str(path)],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "config",
                   "user.email", "test@example.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "config",
                   "user.name", "Test"], check=True, capture_output=True)
    (path / "README.md").write_text("init")
    subprocess.run(["git", "-C", str(path), "add", "README.md"],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "commit", "-m", "init"],
                   check=True, capture_output=True)


def test_worktree_create_makes_dir_and_registers(tmp_path):
    """Worktree.create() creates the worktree dir and registers a git worktree."""
    project = tmp_path / "project"
    project.mkdir()
    _init_git_repo(project)

    wt_path = tmp_path / "wt"
    wt = Worktree(path=wt_path, project_dir=project, ticket_id=42, run_id="abc123")
    assert not wt_path.exists()
    wt.create(base="main")
    try:
        assert wt_path.exists()
        assert wt_path.is_dir()
        # The branch was created.
        result = subprocess.run(
            ["git", "-C", str(project), "branch", "--list", wt.branch],
            capture_output=True, text=True, check=False,
        )
        assert wt.branch in result.stdout
        # And registered as a worktree.
        assert wt.exists()
    finally:
        wt.remove(force=True)


def test_worktree_cycle_create_write_commit_remove(tmp_path):
    """Full cycle: create -> write -> commit -> remove -> dir gone."""
    project = tmp_path / "project"
    project.mkdir()
    _init_git_repo(project)

    wt_path = tmp_path / "wt"
    wt = Worktree(path=wt_path, project_dir=project, ticket_id=42, run_id="abc123")
    wt.create(base="main")

    # Use: write a file inside the worktree and commit it on the new branch.
    (wt_path / "feature.txt").write_text("hello")
    subprocess.run(["git", "-C", str(wt_path), "add", "feature.txt"],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(wt_path), "commit", "-m", "add feature"],
                   check=True, capture_output=True)

    # The worktree's branch is NOT main.
    branch_result = subprocess.run(
        ["git", "-C", str(wt_path), "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True, text=True, check=True,
    )
    assert branch_result.stdout.strip() == wt.branch

    # Remove.
    wt.remove(force=True)
    assert not wt_path.exists()
    # No longer registered as a git worktree.
    assert not wt.exists()


def test_worktree_held_context_manager_creates_and_removes(tmp_path):
    """The `held` context manager creates on entry, removes on exit (keep=False)."""
    project = tmp_path / "project"
    project.mkdir()
    _init_git_repo(project)

    wt_path = tmp_path / "wt"
    wt = Worktree(path=wt_path, project_dir=project, ticket_id=42, run_id="abc123")

    with wt.held(base="main") as yielded_path:
        assert yielded_path == wt_path
        assert wt_path.exists()
        # Commit something so git worktree remove is happy.
        (wt_path / "f.txt").write_text("x")
        subprocess.run(["git", "-C", str(wt_path), "add", "f.txt"],
                       check=True, capture_output=True)
        subprocess.run(["git", "-C", str(wt_path), "commit", "-m", "x"],
                       check=True, capture_output=True)
    # Exited the context; should be cleaned up.
    assert not wt_path.exists()


def test_worktree_held_keep_true_skips_remove(tmp_path):
    """The `held` context manager with keep=True leaves the worktree on disk."""
    project = tmp_path / "project"
    project.mkdir()
    _init_git_repo(project)

    wt_path = tmp_path / "wt"
    wt = Worktree(path=wt_path, project_dir=project, ticket_id=42, run_id="abc123")

    with wt.held(base="main", keep=True):
        assert wt_path.exists()
    # Exited the context; worktree should still be on disk.
    assert wt_path.exists()
    # Clean up manually.
    wt.remove(force=True)


def test_worktree_create_existing_raises(tmp_path):
    """create() on an existing worktree path raises FileExistsError."""
    project = tmp_path / "project"
    project.mkdir()
    _init_git_repo(project)

    wt_path = tmp_path / "wt"
    wt_path.mkdir()  # pre-existing
    wt = Worktree(path=wt_path, project_dir=project, ticket_id=42, run_id="abc123")
    with pytest.raises(FileExistsError):
        wt.create(base="main")


def test_worktree_branch_name_format():
    """Branch name is <prefix>-<ticket>-<runid-prefix> with the
    neutral default prefix."""
    wt = Worktree(path=Path("/tmp/x"), project_dir=Path("/tmp/y"),
                 ticket_id=99, run_id="abcdef123456")
    assert wt.branch == "gameplan/autofix-99-abcdef"


def test_worktree_branch_prefix_env_override(monkeypatch):
    """GAMEPLAN_BRANCH_PREFIX swaps the prefix (e.g. back to the old
    pipeline's for operators with automation watching those names)."""
    monkeypatch.setenv("GAMEPLAN_BRANCH_PREFIX", "iacp/autofix")
    wt = Worktree(path=Path("/tmp/x"), project_dir=Path("/tmp/y"),
                 ticket_id=99, run_id="abcdef123456")
    assert wt.branch == "iacp/autofix-99-abcdef"


def test_worktree_remove_idempotent_on_missing(tmp_path):
    """remove() on a missing worktree is a no-op (idempotent)."""
    project = tmp_path / "project"
    project.mkdir()
    _init_git_repo(project)

    wt_path = tmp_path / "wt"  # never created
    wt = Worktree(path=wt_path, project_dir=project, ticket_id=42, run_id="abc")
    # Should not raise.
    wt.remove(force=True)
    assert not wt_path.exists()


def test_worktree_remove_force_false_does_not_pass_empty_arg(tmp_path):
    """Regression: remove(force=False) used to pass an empty-string arg to git.

    The original implementation had `\"--force\" if force else \"\"` which
    produced an empty-string positional arg that git rejected with
    rc=129 (usage error). Fix: only append --force when force=True.
    """
    project = tmp_path / "project"
    project.mkdir()
    _init_git_repo(project)

    wt_path = tmp_path / "wt"
    wt = Worktree(path=wt_path, project_dir=project, ticket_id=42, run_id="abc")
    wt.create(base="main")
    (wt_path / "f.txt").write_text("x")
    subprocess.run(["git", "-C", str(wt_path), "add", "f.txt"],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(wt_path), "commit", "-m", "x"],
                   check=True, capture_output=True)

    # Remove WITHOUT force should still work (force is for dirty worktrees).
    wt.remove(force=False)
    assert not wt_path.exists()


def test_list_active_rejects_non_worktree_porcelain_lines(monkeypatch):
    """Regression: the pre-fix parser returned literal Path tokens for every
    porcelain line regardless of keyword. For a 2-worktree porcelain record,
    it returned [Path("worktree"), Path("HEAD"), Path("branch"),
    Path("worktree"), Path("HEAD"), Path("branch")] — six entries from
    six lines. The fix filters on "worktree " prefix only, so the result
    must be exactly 2 entries (one per worktree) with the real paths.
    This test asserts both the count (guarding against the old 6-entry
    behavior) and the actual Path values.
    """
    # The literal tokens the buggy parser would return for each line.
    porcelain_output = (
        "worktree /home/user/repo/main-wt\n"
        "HEAD abc123def456\n"
        "branch refs/heads/main\n"
        "\n"
        "worktree /home/user/repo/feature-wt\n"
        "HEAD 789xyzabc\n"
        "branch refs/heads/feature\n"
    )
    mock_result = type("MockResult", (), {"stdout": porcelain_output, "returncode": 0})()
    monkeypatch.setattr(
        "gameplan.core.worktree.subprocess.run",
        lambda *args, **kwargs: mock_result,
    )
    result = Worktree.list_active(Path("/home/user/repo"))
    # The old buggy parser returned 6 entries (one per line, all literal tokens).
    # The fix must return exactly 2 entries (one per "worktree " line).
    assert len(result) == 2, (
        f"Expected 2 worktree paths, got {len(result)}: {result}. "
        "The pre-fix bug would have returned 6 literal Path tokens."
    )
    assert result[0] == Path("/home/user/repo/main-wt")
    assert result[1] == Path("/home/user/repo/feature-wt")
    # Literal tokens from non-worktree lines must never appear.
    assert Path("worktree") not in result
    assert Path("HEAD") not in result
    assert Path("branch") not in result


def test_list_active_parses_porcelain_correctly(monkeypatch):
    """list_active() correctly parses porcelain output, not literal 'worktree'/'HEAD'/'branch'.

    Regression: the old implementation treated every line as a path, returning
    [PosixPath('worktree'), PosixPath('HEAD'), PosixPath('branch')] instead
    of the actual worktree paths.
    """
    # Canonical porcelain output for 2 worktrees.
    porcelain_output = (
        "worktree /home/user/project/main\n"
        "HEAD abc123def456\n"
        "branch refs/heads/main\n"
        "\n"
        "worktree /home/user/project/worktree-42-abc123\n"
        "HEAD 789xyz\n"
        "branch refs/heads/gameplan/autofix-42-abc123\n"
    )
    mock_result = type("MockResult", (), {"stdout": porcelain_output, "returncode": 0})()
    monkeypatch.setattr(
        "gameplan.core.worktree.subprocess.run",
        lambda *args, **kwargs: mock_result,
    )
    result = Worktree.list_active(Path("/home/user/project"))
    assert len(result) == 2
    assert result[0] == Path("/home/user/project/main")
    assert result[1] == Path("/home/user/project/worktree-42-abc123")


def test_list_active_empty(monkeypatch):
    """list_active() returns [] when the porcelain output has no worktree lines.

    Regression: the test previously used a porcelain fixture containing the
    main-repo `worktree ...` line and asserted `[]`, but the implementation
    (which matches the issue's AFTER spec) returns one entry per `worktree `
    line. The fixture must contain no `worktree ` lines for `list_active` to
    legitimately return an empty list.
    """
    # Truly empty porcelain output (zero worktree entries).
    porcelain_output = ""
    mock_result = type("MockResult", (), {"stdout": porcelain_output, "returncode": 0})()
    monkeypatch.setattr(
        "gameplan.core.worktree.subprocess.run",
        lambda *args, **kwargs: mock_result,
    )
    result = Worktree.list_active(Path("/home/user/project"))
    assert result == []


def test_list_active_single_worktree(monkeypatch):
    """list_active() returns a 1-entry list when porcelain has exactly one
    `worktree` line.

    Regression: the previous fixture included the main-repo entry plus one
    extra worktree, but the implementation (matching the issue's AFTER spec)
    returns one Path per `worktree ` line. The fixture here contains exactly
    one such line so the result is a 1-entry list.
    """
    porcelain_output = (
        "worktree /home/user/project/feature-worktree\n"
        "HEAD 789xyzabc\n"
        "branch refs/heads/feature-branch\n"
    )
    mock_result = type("MockResult", (), {"stdout": porcelain_output, "returncode": 0})()
    monkeypatch.setattr(
        "gameplan.core.worktree.subprocess.run",
        lambda *args, **kwargs: mock_result,
    )
    result = Worktree.list_active(Path("/home/user/project"))
    assert len(result) == 1
    assert result[0] == Path("/home/user/project/feature-worktree")


def test_list_active_rejects_literal_worktree_head_branch_tokens(monkeypatch):
    """Regression hardening: list_active() must never return literal
    Path('worktree'), Path('HEAD'), or Path('branch') tokens.

    The pre-fix parser treated every porcelain line as a path, so its output
    contained exactly those three literal Path objects per worktree entry
    (along with the real path on its own line). The corrected parser must
    return zero occurrences of these literal tokens for any porcelain input.
    """
    porcelain_output = (
        "worktree /home/user/project/main\n"
        "HEAD abc123def456\n"
        "branch refs/heads/main\n"
        "\n"
        "worktree /home/user/project/worktree-42-abc123\n"
        "HEAD 789xyz\n"
        "branch refs/heads/gameplan/autofix-42-abc123\n"
    )
    mock_result = type("MockResult", (), {"stdout": porcelain_output, "returncode": 0})()
    monkeypatch.setattr(
        "gameplan.core.worktree.subprocess.run",
        lambda *args, **kwargs: mock_result,
    )
    result = Worktree.list_active(Path("/home/user/project"))
    # No entry should be one of the literal tokens the buggy parser returned.
    forbidden = {Path("worktree"), Path("HEAD"), Path("branch")}
    for entry in result:
        assert entry not in forbidden, (
            f"list_active returned literal token {entry!r} — the pre-fix "
            "buggy parser is back. Each porcelain non-worktree line must be "
            "skipped, not parsed as a path."
        )
    # And the real paths must be present.
    assert Path("/home/user/project/main") in result
    assert Path("/home/user/project/worktree-42-abc123") in result
    # Result length must equal the count of 'worktree ' lines (2), not the
    # total line count (6) — a direct guard against re-introducing the bug.
    assert len(result) == 2


def test_list_active_locked_prunable_bare_keywords_never_leak(monkeypatch):
    """list_active() handles the remaining porcelain record keywords:
    `locked [reason]`, `prunable [reason]`, and `bare`.

    Robustness: porcelain can also emit these metadata lines, e.g.:
        worktree /path/to/wt
        HEAD abc123...
        branch refs/heads/x
        locked reason text

        worktree /path/to/wt2
        HEAD def456...
        detached
        prunable gitdir file points to non-existent location

        worktree /path/to/bare
        bare
    The parser only consumes `worktree ` lines, so each record must still
    surface exactly one real path, and none of the metadata keyword tokens
    may leak into the result as a literal Path.
    """
    porcelain_output = (
        "worktree /home/user/project/main\n"
        "HEAD abc123def456\n"
        "branch refs/heads/main\n"
        "\n"
        "worktree /home/user/project/locked-wt\n"
        "HEAD 111aaa\n"
        "branch refs/heads/locked-branch\n"
        "locked admin hold\n"
        "\n"
        "worktree /home/user/project/prunable-wt\n"
        "HEAD 222bbb\n"
        "detached\n"
        "prunable gitdir file points to non-existent location\n"
        "\n"
        "worktree /home/user/project/bare-wt\n"
        "bare\n"
    )
    mock_result = type("MockResult", (), {"stdout": porcelain_output, "returncode": 0})()
    monkeypatch.setattr(
        "gameplan.core.worktree.subprocess.run",
        lambda *args, **kwargs: mock_result,
    )
    result = Worktree.list_active(Path("/home/user/project"))
    # One entry per record — the parser never splits or drops records.
    assert len(result) == 4
    assert result == [
        Path("/home/user/project/main"),
        Path("/home/user/project/locked-wt"),
        Path("/home/user/project/prunable-wt"),
        Path("/home/user/project/bare-wt"),
    ]
    # Every porcelain metadata keyword token must be excluded.
    forbidden = {
        Path("worktree"), Path("HEAD"), Path("branch"),
        Path("detached"), Path("locked"), Path("prunable"), Path("bare"),
    }
    for entry in result:
        assert entry not in forbidden, (
            f"list_active returned a literal porcelain token {entry!r} "
            "instead of a real worktree path."
        )


def test_list_active_detached_head_worktree(monkeypatch):
    """list_active() handles a detached-HEAD worktree: porcelain emits a
    'detached' keyword line and NO 'branch' line for it.

    Robustness: a worktree checked out at a detached HEAD produces a record
    like:
        worktree /path/to/wt
        HEAD abc123...
        detached
    The parser only consumes `worktree ` lines, so a detached worktree must
    still surface exactly one path, and the `detached` token must never leak
    into the result as a literal Path.
    """
    porcelain_output = (
        "worktree /home/user/project/main\n"
        "HEAD abc123def456\n"
        "branch refs/heads/main\n"
        "\n"
        "worktree /home/user/project/detached-wt\n"
        "HEAD 789xyzabc\n"
        "detached\n"
    )
    mock_result = type("MockResult", (), {"stdout": porcelain_output, "returncode": 0})()
    monkeypatch.setattr(
        "gameplan.core.worktree.subprocess.run",
        lambda *args, **kwargs: mock_result,
    )
    result = Worktree.list_active(Path("/home/user/project"))
    # Both the main repo and the detached worktree resolve to real paths.
    assert len(result) == 2
    assert result[0] == Path("/home/user/project/main")
    assert result[1] == Path("/home/user/project/detached-wt")
    # The 'detached' keyword token must never be parsed as a path.
    assert Path("detached") not in result
    # And the standard literal tokens remain excluded as well.
    forbidden = {Path("worktree"), Path("HEAD"), Path("branch"), Path("detached")}
    for entry in result:
        assert entry not in forbidden, (
            f"list_active returned a literal porcelain token {entry!r} "
            "instead of a real worktree path."
        )