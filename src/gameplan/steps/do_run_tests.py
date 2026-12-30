"""DoRunTestsStep — build + test the changes, optionally deferred.

Pure verb: run `xcodebuild` (or other test runner per the project's
runner config) against the working branch, parse output, return
RunTestsResult.

Defer flag: when state.defer_sim_tests is True, record the intent
to defer but report `passed` so the runner doesn't gate on tests
per-ticket. The batch-end runner (separate ticket) consolidates
all deferred tests into one run for efficiency.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from gameplan.step import Step, step
from gameplan.steps._helpers.results import RunTestsResult


@step
class DoRunTestsStep(Step):
    name = "do_run_tests"

    def run(self, state: dict[str, Any], profiles: list[Any]) -> RunTestsResult:
        worktree = state.get("worktree_path")
        if not worktree:
            return RunTestsResult(outcome="failed", test_log="no worktree path in state")

        if state.get("skip_tests"):
            return RunTestsResult(outcome="passed", test_log="tests skipped per flag")

        if state.get("defer_sim_tests"):
            return RunTestsResult(
                outcome="deferred",
                test_log="sim tests deferred to batch-end runner",
            )

        cwd = Path(str(worktree))

        # Configured command path (project-agnostic): the plan's
        # test_command runs in the worktree; exit 0 = passed.
        # PYTHONPATH gets the worktree's src/ when present — an
        # editable install points at the MAIN checkout, and the
        # gate must exercise the BRANCH's code, not main's (run
        # f854bfd3: tests imported main's cli.py and failed on
        # code the branch had already added).
        test_command = state.get("test_command")
        if test_command:
            import os

            env = dict(os.environ)
            src_dir = cwd / "src"
            if src_dir.is_dir():
                env["PYTHONPATH"] = (
                    f"{src_dir}:{env['PYTHONPATH']}"
                    if env.get("PYTHONPATH") else str(src_dir)
                )
            try:
                result = subprocess.run(
                    ["sh", "-c", str(test_command)],
                    cwd=str(cwd), env=env,
                    capture_output=True, text=True, timeout=900,
                )
            except subprocess.TimeoutExpired:
                return RunTestsResult(
                    outcome="infra-failure", test_log="test command timed out",
                )
            log_path = cwd / "test_log.txt"
            log_path.write_text(result.stdout + "\n-- STDERR --\n" + result.stderr)
            outcome = "passed" if result.returncode == 0 else "failed"
            return RunTestsResult(
                outcome=outcome,
                test_log=(result.stdout + result.stderr)[-2000:],
                test_log_path=str(log_path),
            )

        # xcodebuild path (iOS projects): the scheme is REQUIRED —
        # the pre-field version silently defaulted to one app's
        # scheme, which is how a Python repo "failed" its gate.
        scheme = state.get("test_scheme") or state.get("scheme")
        if not scheme:
            return RunTestsResult(
                outcome="failed",
                test_log=(
                    "no test gate configured: set test_command (shell) or "
                    "test_scheme (xcodebuild) on this plan step"
                ),
            )
        cmd = [
            "xcodebuild",
            "-scheme", str(scheme),
            "-destination", str(state.get("test_destination") or "platform=iOS Simulator,name=iPhone 17"),
            "build-for-testing",
        ]
        try:
            result = subprocess.run(
                cmd, cwd=str(cwd),
                capture_output=True, text=True, timeout=900,
            )
            log_path = cwd / "test_log.txt"
            log_path.write_text(result.stdout + "\n-- STDERR --\n" + result.stderr)
            outcome = "passed" if result.returncode == 0 else "failed"
            return RunTestsResult(
                outcome=outcome,
                test_log=result.stdout[-2000:],
                test_log_path=str(log_path),
            )
        except subprocess.TimeoutExpired:
            return RunTestsResult(outcome="infra-failure", test_log="xcodebuild timed out")
        except FileNotFoundError:
            return RunTestsResult(outcome="infra-failure", test_log="xcodebuild not on PATH")