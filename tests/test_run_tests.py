"""do_run_tests tests — the configurable test_command gate."""

from __future__ import annotations

from pathlib import Path


class TestConfiguredTestCommand:
    """The project-agnostic test_command path (run f854bfd3: the
    hardcoded xcodebuild gate failed a Python repo)."""

    def test_passing_command_is_passed(self, tmp_path: Path) -> None:
        from gameplan.steps.do_run_tests import DoRunTestsStep

        result = DoRunTestsStep().run(
            {"worktree_path": str(tmp_path), "test_command": "exit 0"}, [],
        )
        assert result.outcome == "passed"

    def test_failing_command_is_failed(self, tmp_path: Path) -> None:
        from gameplan.steps.do_run_tests import DoRunTestsStep

        result = DoRunTestsStep().run(
            {"worktree_path": str(tmp_path), "test_command": "exit 3"}, [],
        )
        assert result.outcome == "failed"
        assert (tmp_path / "test_log.txt").is_file()

    def test_worktree_src_lands_on_pythonpath(self, tmp_path: Path) -> None:
        """The gate must exercise the BRANCH's code, not main's
        (editable installs point at the main checkout). The check
        is whether PYTHONPATH *contains* the worktree's src/, not
        whether it starts with it — the test runner itself usually
        sets PYTHONPATH (e.g. pytest's conftest or our editable
        install), so we look for the worktree path as a substring.
        """
        import sys
        from gameplan.steps.do_run_tests import DoRunTestsStep

        (tmp_path / "src").mkdir()
        # Use sys.executable explicitly: the venv's `python` binary
        # is not always on PATH (e.g. when pytest runs from the
        # Hermes kernel which strips PATH to its own prefix).
        result = DoRunTestsStep().run(
            {
                "worktree_path": str(tmp_path),
                "test_command": (
                    f"{sys.executable} -c \"import os,sys; "
                    f"sys.exit(0 if '" + str(tmp_path) + "/src' in os.environ.get('PYTHONPATH','') else 1)\""
                ),
            },
            [],
        )
        assert result.outcome == "passed", (
            f"PYTHONPATH did not include the worktree src dir. "
            f"test_log:\n{result.test_log}"
        )

    def test_plan_field_loads(self) -> None:
        from gameplan.plan import Step

        s = Step.from_yaml({"id": "t", "step": "do_run_tests",
                            "test_command": "pytest -q"})
        assert s.test_command == "pytest -q"
        assert Step.from_yaml({"id": "t", "step": "do_run_tests"}).test_command is None

    def test_xcodebuild_path_requires_a_scheme(self, tmp_path: Path) -> None:
        """No test_command and no test_scheme → a clear config
        error, not a silent build of someone else's app."""
        from gameplan.steps.do_run_tests import DoRunTestsStep

        result = DoRunTestsStep().run({"worktree_path": str(tmp_path)}, [])
        assert result.outcome == "failed"
        assert "test_command" in result.test_log
        assert "test_scheme" in result.test_log
