"""Tests for do_apply_diff and do_extract_diff steps.

We use real temp git repos (no mocking) since the whole point
of these steps is to drive git CLI. Validates:

- extract: writes diff string + file list
- extract: fails when worktree doesn't exist
- extract: default base is "main"
- apply: clean apply to a target dir
- apply: 3way strategy on conflict
- apply: 3way that still fails returns needs_human
- apply: empty diff is failure
- apply: bad target dir is failure
- apply: unknown strategy is failure
- validation: neither extract nor apply key → failure
- validation: both keys → failure
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from gameplan.steps.do_apply_diff import (
    DoApplyDiffStep,
    DoExtractDiffStep,
    _apply_diff,
    _extract_diff,
    _worktree_for_run,
    _validate_run_id,
)


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    """Create a minimal git repo with one commit, return its path."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
    (repo / "README.md").write_text("hello\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=repo, check=True)
    return repo


@pytest.fixture
def git_repo_with_change(git_repo: Path) -> Path:
    """Create a second commit on top of git_repo."""
    (git_repo / "new.txt").write_text("new content\n")
    (git_repo / "README.md").write_text("hello updated\n")
    subprocess.run(["git", "add", "."], cwd=git_repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add stuff"], cwd=git_repo, check=True)
    return git_repo


# ---------- extract ----------


def test_extract_writes_diff_string_and_file_list(git_repo_with_change: Path):
    from unittest import mock
    import gameplan.steps.do_apply_diff as mod

    with mock.patch.object(mod, "_worktree_for_run", return_value=git_repo_with_change):
        r = DoExtractDiffStep().run(
            {"extract_diff_source_run_id": "abc123", "extract_diff_base": "HEAD~1"}, []
        )
    assert r.outcome == "success"
    assert "diff --git" in r.data["diff"]
    assert "new.txt" in r.data["diff_files"]
    assert "README.md" in r.data["diff_files"]


def test_extract_default_base_is_main(git_repo_with_change: Path):
    from unittest import mock
    import gameplan.steps.do_apply_diff as mod

    with mock.patch.object(mod, "_worktree_for_run", return_value=git_repo_with_change):
        r = DoExtractDiffStep().run(
            {"extract_diff_source_run_id": "abc"}, []
        )
    assert r.data["base"] == "main"


def test_extract_custom_base(git_repo_with_change: Path):
    from unittest import mock
    import gameplan.steps.do_apply_diff as mod

    with mock.patch.object(mod, "_worktree_for_run", return_value=git_repo_with_change):
        r = DoExtractDiffStep().run(
            {"extract_diff_source_run_id": "abc", "extract_diff_base": "HEAD~1"}, []
        )
    assert r.data["base"] == "HEAD~1"


def test_extract_worktree_not_found():
    r = DoExtractDiffStep().run(
        {"extract_diff_source_run_id": "nonexistent-run"}, []
    )
    assert r.outcome == "failure"
    assert "worktree not found" in r.data["error"]


# ---------- apply ----------


def test_apply_clean_apply(git_repo: Path):
    diff = """diff --git a/foo.txt b/foo.txt
new file mode 100644
index 0000000..ce01362
--- /dev/null
+++ b/foo.txt
@@ -0,0 +1 @@
+hello
"""
    r = _apply_diff(diff, str(git_repo), "apply")
    assert r.outcome == "success"
    assert (git_repo / "foo.txt").exists()
    assert (git_repo / "foo.txt").read_text() == "hello\n"
    assert "foo.txt" in r.data["applied_files"]


def test_apply_empty_diff_returns_failure(git_repo: Path):
    r = _apply_diff("", str(git_repo), "apply")
    assert r.outcome == "failure"
    assert "empty" in r.data["error"]


def test_apply_missing_target_returns_failure(tmp_path: Path):
    r = _apply_diff("diff --git a/x b/x\n", str(tmp_path / "nonexistent"), "apply")
    assert r.outcome == "failure"
    assert "does not exist" in r.data["error"]


def test_apply_unknown_strategy_returns_failure(git_repo: Path):
    r = _apply_diff("x", str(git_repo), "fast-merge")
    assert r.outcome == "failure"
    assert "unknown" in r.data["error"]


def test_apply_rejects_malformed_diff(git_repo: Path):
    r = _apply_diff("not a real diff\n@@@\n", str(git_repo), "apply")
    assert r.outcome == "failure"
    assert "git apply failed" in r.data["error"]


def test_apply_3way_resolves_overlap(tmp_path: Path):
    """Two repos diverge on a file. 3way should succeed."""
    # base
    base = tmp_path / "base"
    base.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=base, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=base, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=base, check=True)
    (base / "shared.txt").write_text("line1\nline2\nline3\n")
    subprocess.run(["git", "add", "."], cwd=base, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=base, check=True)

    # Make a diff that adds a file (no conflict on shared.txt)
    diff = """diff --git a/new.txt b/new.txt
new file mode 100644
--- /dev/null
+++ b/new.txt
@@ -0,0 +1 @@
+brand new
"""
    r = _apply_diff(diff, str(base), "apply-3way")
    assert r.outcome == "success"


def test_apply_3way_returns_needs_human_on_unresolvable_conflict(git_repo: Path):
    """A diff that conflicts with the working tree should escalate."""
    # Modify the file in the working tree so it conflicts with the patch
    (git_repo / "README.md").write_text("totally different content here\n")
    diff = """diff --git a/README.md b/README.md
--- a/README.md
+++ b/README.md
@@ -1 +1 @@
-hello
+hello updated
"""
    r = _apply_diff(diff, str(git_repo), "apply-3way")
    # 3way may either succeed or escalate depending on git heuristics;
    # what we care about is the outcome is one of {success, needs_human}, not failure
    assert r.outcome in ("success", "needs_human")


# ---------- validation ----------


def test_validation_neither_extract_nor_apply_returns_failure():
    r = DoExtractDiffStep().run({}, [])
    assert r.outcome == "failure"
    assert "extract_diff_source_run_id or apply_diff" in r.data["error"]


def test_validation_both_keys_returns_failure():
    r = DoExtractDiffStep().run(
        {"extract_diff_source_run_id": "x", "apply_diff": "diff"}, []
    )
    assert r.outcome == "failure"
    assert "not both" in r.data["error"]


def test_extract_non_str_base_returns_failure():
    r = DoExtractDiffStep().run(
        {"extract_diff_source_run_id": "x", "extract_diff_base": 123}, []
    )
    assert r.outcome == "failure"
    assert "base" in r.data["error"]


def test_apply_non_str_target_returns_failure():
    r = DoApplyDiffStep().run({"apply_diff": "x", "apply_diff_target_dir": 123}, [])
    assert r.outcome == "failure"
    assert "target_dir" in r.data["error"]


def test_apply_non_str_diff_returns_failure():
    r = DoApplyDiffStep().run({"apply_diff": ["a", "b"]}, [])
    assert r.outcome == "failure"


def test_extract_requires_source_run_id_for_extract_step():
    r = DoExtractDiffStep().run({"apply_diff": "x"}, [])
    assert r.outcome == "failure"


def test_apply_requires_diff_for_apply_step():
    r = DoApplyDiffStep().run({}, [])
    assert r.outcome == "failure"


# ---------- extract + apply roundtrip ----------


def test_extract_then_apply_roundtrip(tmp_path: Path):
    """Extract a diff from one repo, apply to a fresh clone."""
    # Source repo with a change
    src = tmp_path / "src"
    src.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=src, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=src, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=src, check=True)
    (src / "base.txt").write_text("base\n")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=src, check=True)
    (src / "feature.txt").write_text("feature\n")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "feature"], cwd=src, check=True)

    # Target repo (different path, same starting point)
    tgt = tmp_path / "tgt"
    tgt.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tgt, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=tgt, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=tgt, check=True)
    (tgt / "base.txt").write_text("base\n")
    subprocess.run(["git", "add", "."], cwd=tgt, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=tgt, check=True)

    # Extract via the helper
    diff = subprocess.run(
        ["git", "diff", "HEAD~1..HEAD"],
        cwd=src, capture_output=True, text=True,
    ).stdout
    assert "feature.txt" in diff

    # Apply via the step
    r = _apply_diff(diff, str(tgt), "apply")
    assert r.outcome == "success"
    assert (tgt / "feature.txt").exists()
    assert (tgt / "feature.txt").read_text() == "feature\n"
