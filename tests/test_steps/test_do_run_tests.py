"""Tests for the do_run_tests step."""

from __future__ import annotations

import gameplan.steps  # noqa: F401  -- registers all steps via decorators
from gameplan.step import instantiate_step


def test_do_run_tests_step_instantiable():
    step = instantiate_step("do_run_tests")
    assert step.name == "do_run_tests"



def test_do_run_tests_happy_path(tmp_path, monkeypatch):
    """xcodebuild exits 0 -> outcome=passed."""
    from gameplan.steps._helpers.results import RunTestsResult
    from unittest.mock import MagicMock

    worktree = tmp_path / "wt"
    worktree.mkdir()

    def fake_run(cmd, cwd, capture_output, text, timeout):
        m = MagicMock()
        m.returncode = 0
        m.stdout = "** BUILD SUCCEEDED **\n"
        m.stderr = ""
        return m

    monkeypatch.setattr("subprocess.run", fake_run)
    step = instantiate_step("do_run_tests")
    state = {"worktree_path": str(worktree), "scheme": "ExampleApp"}
    result = step.run(state=state, profiles=[])
    assert isinstance(result, RunTestsResult)
    assert result.outcome == "passed"
    assert "BUILD SUCCEEDED" in result.test_log
    assert result.test_log_path


def test_do_run_tests_failure_exit_code(tmp_path, monkeypatch):
    """xcodebuild exits 1 -> outcome=failed."""
    from pathlib import Path
    from gameplan.steps._helpers.results import RunTestsResult
    from unittest.mock import MagicMock

    worktree = tmp_path / "wt"
    worktree.mkdir()

    def fake_run(cmd, cwd, capture_output, text, timeout):
        m = MagicMock()
        m.returncode = 1
        m.stdout = ""
        m.stderr = "error: linker failed"
        return m

    monkeypatch.setattr("subprocess.run", fake_run)
    step = instantiate_step("do_run_tests")
    state = {"worktree_path": str(worktree), "scheme": "ExampleApp"}
    result = step.run(state=state, profiles=[])
    assert isinstance(result, RunTestsResult)
    assert result.outcome == "failed"
    # The step writes stdout (last 2000 chars) to test_log and the full
    # stdout+stderr to test_log.txt. Since stdout was empty here, check
    # the file for stderr.
    log_file = Path(result.test_log_path)
    assert log_file.exists()
    assert "linker failed" in log_file.read_text()


def test_do_run_tests_missing_worktree():
    """No worktree_path in state -> outcome=failed, no subprocess call."""
    from gameplan.steps._helpers.results import RunTestsResult

    step = instantiate_step("do_run_tests")
    state = {}  # no worktree_path
    result = step.run(state=state, profiles=[])
    assert isinstance(result, RunTestsResult)
    assert result.outcome == "failed"
    assert "no worktree path in state" in result.test_log


def test_do_run_tests_skip_tests_flag(tmp_path):
    """state.skip_tests=True -> outcome=passed without invoking subprocess."""
    from gameplan.steps._helpers.results import RunTestsResult
    from unittest.mock import patch

    step = instantiate_step("do_run_tests")
    state = {"worktree_path": str(tmp_path), "skip_tests": True}
    with patch("subprocess.run") as mock_run:
        result = step.run(state=state, profiles=[])
    assert isinstance(result, RunTestsResult)
    assert result.outcome == "passed"
    assert "tests skipped per flag" in result.test_log
    mock_run.assert_not_called()


def test_do_run_tests_defer_sim_tests(tmp_path):
    """state.defer_sim_tests=True -> outcome=deferred without invoking subprocess."""
    from gameplan.steps._helpers.results import RunTestsResult
    from unittest.mock import patch

    step = instantiate_step("do_run_tests")
    state = {"worktree_path": str(tmp_path), "defer_sim_tests": True}
    with patch("subprocess.run") as mock_run:
        result = step.run(state=state, profiles=[])
    assert isinstance(result, RunTestsResult)
    assert result.outcome == "deferred"
    assert "batch-end runner" in result.test_log
    mock_run.assert_not_called()


def test_do_run_tests_subprocess_timeout(tmp_path, monkeypatch):
    """subprocess.run raises TimeoutExpired -> outcome=infra-failure."""
    from gameplan.steps._helpers.results import RunTestsResult
    import subprocess as sp

    worktree = tmp_path / "wt"
    worktree.mkdir()
    def raise_timeout(*a, **k):
        raise sp.TimeoutExpired(cmd="xcodebuild", timeout=900)
    monkeypatch.setattr("subprocess.run", raise_timeout)

    step = instantiate_step("do_run_tests")
    state = {"worktree_path": str(worktree), "scheme": "ExampleApp"}
    result = step.run(state=state, profiles=[])
    assert result.outcome == "infra-failure"
    assert "timed out" in result.test_log
