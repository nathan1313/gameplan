"""Tests for do_dispatch_batch step.

Strategy: mock subprocess.Popen to immediately write the
final-outcome status file at the dispatcher's chosen path.
This way the dispatcher's poll loop reads "completed" on the
first poll and exits successfully. We test the contract:
what state the step reads, what it writes, how it aggregates
outcomes.

We also exercise the validation paths (missing required state,
malformed batch_tickets) which need no subprocess at all.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any
from unittest import mock

import pytest


# ---------------------------------------------------------------------
# Validation: missing or malformed state keys -> failure
# ---------------------------------------------------------------------


class TestValidation:
    def _run(self, **state_overrides) -> Any:
        from gameplan.steps.do_dispatch_batch import DoDispatchBatchStep
        state = {
            "batch_tickets": [("example/project", 1)],
            "dispatch_plan": "noop",
        }
        state.update(state_overrides)
        return DoDispatchBatchStep().run(state, profiles=[])

    def test_missing_batch_tickets_is_failure(self) -> None:
        result = self._run(batch_tickets=None)
        assert result.outcome == "failure"
        assert "batch_tickets" in result.data["summary"]

    def test_empty_batch_tickets_is_failure(self) -> None:
        result = self._run(batch_tickets=[])
        assert result.outcome == "failure"

    def test_malformed_entry_is_failure(self) -> None:
        result = self._run(batch_tickets=[("just-owner",)])
        assert result.outcome == "failure"

    def test_missing_dispatch_plan_is_failure(self) -> None:
        result = self._run(dispatch_plan=None)
        assert result.outcome == "failure"
        assert "dispatch_plan" in result.data["summary"]

    def test_extra_args_must_be_list(self) -> None:
        result = self._run(dispatch_extra_args="not a list")
        assert result.outcome == "failure"

    def test_ticket_id_must_be_int(self) -> None:
        result = self._run(batch_tickets=[("x/y", "not-an-int")])
        assert result.outcome == "failure"

    def test_owner_repo_must_contain_slash(self) -> None:
        result = self._run(batch_tickets=[("no-slash", 1)])
        assert result.outcome == "failure"


# ---------------------------------------------------------------------
# Outcome aggregation helpers
# ---------------------------------------------------------------------


def _make_factory_with_outcomes(outcomes: list[dict[str, Any]]):
    """Return a Popen factory that writes the supplied outcomes
    to whatever status-file path the dispatcher passes.
    """
    call_count = [0]

    def factory(argv, *args, **kwargs):
        sf = None
        for i, tok in enumerate(argv):
            if tok == "--detach-status-file" and i + 1 < len(argv):
                sf = argv[i + 1]
                break
        assert sf is not None, f"--detach-status-file missing from argv: {argv}"
        sf_path = Path(sf)
        sf_path.parent.mkdir(parents=True, exist_ok=True)
        idx = call_count[0]
        call_count[0] += 1
        if idx < len(outcomes):
            content = dict(outcomes[idx])
            content.setdefault("started_at", "2026-09-22T10:00:00+00:00")
            content.setdefault("ended_at", "2026-09-22T10:01:00+00:00")
            sf_path.write_text(json.dumps(content))
        else:
            sf_path.write_text(json.dumps({"status": "starting", "run_id": ""}))
        proc = mock.MagicMock()
        proc.pid = 99999 + idx
        return proc

    return factory


def _make_starting_factory():
    """Factory that always writes a 'starting' marker (never finalizes).
    Used to test the timeout path.
    """

    def factory(argv, *args, **kwargs):
        sf = None
        for i, tok in enumerate(argv):
            if tok == "--detach-status-file" and i + 1 < len(argv):
                sf = argv[i + 1]
        sf_path = Path(sf)
        sf_path.parent.mkdir(parents=True, exist_ok=True)
        sf_path.write_text(json.dumps({"status": "starting", "run_id": ""}))
        proc = mock.MagicMock()
        proc.pid = 99999
        return proc

    return factory


def _make_raising_factory(error: OSError):
    """Factory that raises OSError on every Popen call."""

    def factory(*args, **kwargs):
        raise error

    return factory


def _run_with(outcomes: list[dict[str, Any]] | None = None,
              factory_error: OSError | None = None,
              **state_overrides) -> Any:
    """Run the step with subprocess.Popen mocked.
    Pass outcomes (per-ticket final status) OR factory_error to
    simulate OSError on spawn.
    """
    from gameplan.steps.do_dispatch_batch import DoDispatchBatchStep

    state: dict[str, Any] = {
        "batch_tickets": [("example/project", 1), ("example/project", 2)],
        "dispatch_plan": "noop",
        "dispatch_poll_interval_seconds": 0.05,
        "dispatch_timeout_seconds": 2,
    }
    state.update(state_overrides)

    if outcomes is not None:
        factory = _make_factory_with_outcomes(outcomes)
    else:
        assert factory_error is not None
        factory = _make_raising_factory(factory_error)

    # Patch BOTH subprocess.Popen globals: the step's module-level
    # `import subprocess` bound the reference at load time, so
    # mocking just the global isn't enough.
    with mock.patch("subprocess.Popen", side_effect=factory), \
         mock.patch("gameplan.steps.do_dispatch_batch.subprocess.Popen", side_effect=factory):
        return DoDispatchBatchStep().run(state, profiles=[])


# ---------------------------------------------------------------------
# Outcome aggregation tests
# ---------------------------------------------------------------------


class TestOutcomeAggregation:
    def test_all_completed_returns_success(self) -> None:
        result = _run_with(outcomes=[
            {"status": "completed", "run_id": "run-aaa"},
            {"status": "completed", "run_id": "run-bbb"},
        ])
        assert result.outcome == "success", result.data["summary"]
        assert result.data["dispatch_results"][0]["status"] == "completed"
        assert result.data["dispatch_results"][1]["status"] == "completed"
        assert len(result.data["dispatch_results"]) == 2

    def test_any_failure_returns_failure(self) -> None:
        result = _run_with(outcomes=[
            {"status": "completed", "run_id": "run-aaa"},
            {"status": "failed", "run_id": "run-bbb",
             "error": "validator rejected the fix"},
        ])
        assert result.outcome == "failure"
        assert result.data["dispatch_results"][1]["status"] == "failed"

    def test_any_infra_failure_returns_infra_failure(self) -> None:
        result = _run_with(outcomes=[
            {"status": "completed", "run_id": "run-aaa"},
            {"status": "infra-failure", "run_id": "",
             "error": "DB connection refused"},
        ])
        assert result.outcome == "infra-failure"

    def test_spawn_failure_is_infra_failure(self) -> None:
        result = _run_with(factory_error=OSError("simulated Popen failure"))
        assert result.outcome == "infra-failure"
        assert "simulated Popen failure" in result.data["dispatch_results"][0]["error"]

    def test_timeout_when_daemon_never_starts(self) -> None:
        """If the factory writes 'starting' forever, the dispatcher
        hits its timeout and returns infra-failure with each
        ticket marked 'timeout'.
        """
        from gameplan.steps.do_dispatch_batch import DoDispatchBatchStep

        state: dict[str, Any] = {
            "batch_tickets": [("example/project", 1)],
            "dispatch_plan": "noop",
            "dispatch_poll_interval_seconds": 0.05,
            "dispatch_timeout_seconds": 0.3,
        }
        factory = _make_starting_factory()
        with mock.patch("subprocess.Popen", side_effect=factory), \
             mock.patch("gameplan.steps.do_dispatch_batch.subprocess.Popen", side_effect=factory):
            result = DoDispatchBatchStep().run(state, profiles=[])
        assert result.outcome == "infra-failure"
        assert result.data["dispatch_results"][0]["status"] == "timeout"


# ---------------------------------------------------------------------
# State written
# ---------------------------------------------------------------------


class TestStateWritten:
    """The step writes state.dispatch_results and state.dispatch_run_ids
    so downstream steps can route on per-ticket outcomes.
    """

    def test_results_per_ticket(self) -> None:
        from gameplan.steps.do_dispatch_batch import DoDispatchBatchStep

        state: dict[str, Any] = {
            "batch_tickets": [("example/project", 1), ("example/project", 2)],
            "dispatch_plan": "noop",
            "dispatch_poll_interval_seconds": 0.05,
            "dispatch_timeout_seconds": 2,
        }
        outcomes = [
            {"status": "completed", "run_id": "run-aaa",
             "started_at": "2026-09-22T10:00:00+00:00",
             "ended_at": "2026-09-22T10:01:00+00:00"},
            {"status": "completed", "run_id": "run-bbb",
             "started_at": "2026-09-22T10:00:00+00:00",
             "ended_at": "2026-09-22T10:01:30+00:00"},
        ]
        factory = _make_factory_with_outcomes(outcomes)
        with mock.patch("subprocess.Popen", side_effect=factory), \
             mock.patch("gameplan.steps.do_dispatch_batch.subprocess.Popen", side_effect=factory):
            result = DoDispatchBatchStep().run(state, profiles=[])
        assert result.outcome == "success"
        assert "dispatch_results" in state
        assert "dispatch_run_ids" in state
        assert len(state["dispatch_results"]) == 2
        assert len(state["dispatch_run_ids"]) == 2
        assert state["dispatch_results"][0]["run_id"] == "run-aaa"
        assert state["dispatch_results"][1]["run_id"] == "run-bbb"
        # Elapsed time computed from started/ended.
        assert state["dispatch_results"][0]["elapsed_seconds"] == 60.0
        assert state["dispatch_results"][1]["elapsed_seconds"] == 90.0


# ---------------------------------------------------------------------
# Step info integration
# ---------------------------------------------------------------------


class TestHaltTreatment:
    """Children whose final status is 'needs_human' (do_halt was
    the last step) are classified per dispatch_halt_treatment:
      "failure" (default) → batch failure
      "success" → batch success
      "infra-failure" → batch infra-failure
    Children in any other non-target status are unaffected.
    """

    def test_halt_default_is_failure(self) -> None:
        from gameplan.steps.do_dispatch_batch import DoDispatchBatchStep
        state: dict[str, Any] = {
            "batch_tickets": [("example/project", 1)],
            "dispatch_plan": "noop",
            "dispatch_poll_interval_seconds": 0.05,
            "dispatch_timeout_seconds": 2,
        }
        outcomes = [{"status": "needs_human", "run_id": "run-h1",
                     "started_at": "2026-09-22T10:00:00+00:00",
                     "ended_at": "2026-09-22T10:00:30+00:00"}]
        factory = _make_factory_with_outcomes(outcomes)
        with mock.patch("subprocess.Popen", side_effect=factory), \
             mock.patch("gameplan.steps.do_dispatch_batch.subprocess.Popen", side_effect=factory):
            result = DoDispatchBatchStep().run(state, profiles=[])
        assert result.outcome == "failure"
        assert "1 halted" in result.data["summary"]

    def test_halt_treatment_success(self) -> None:
        from gameplan.steps.do_dispatch_batch import DoDispatchBatchStep
        state: dict[str, Any] = {
            "batch_tickets": [("example/project", 1), ("example/project", 2)],
            "dispatch_plan": "noop",
            "dispatch_poll_interval_seconds": 0.05,
            "dispatch_timeout_seconds": 2,
            "dispatch_halt_treatment": "success",
        }
        outcomes = [
            {"status": "needs_human", "run_id": "run-h1",
             "started_at": "2026-09-22T10:00:00+00:00",
             "ended_at": "2026-09-22T10:00:30+00:00"},
            {"status": "completed", "run_id": "run-c2",
             "started_at": "2026-09-22T10:00:00+00:00",
             "ended_at": "2026-09-22T10:01:00+00:00"},
        ]
        factory = _make_factory_with_outcomes(outcomes)
        with mock.patch("subprocess.Popen", side_effect=factory), \
             mock.patch("gameplan.steps.do_dispatch_batch.subprocess.Popen", side_effect=factory):
            result = DoDispatchBatchStep().run(state, profiles=[])
        assert result.outcome == "success"
        assert "1 halted" in result.data["summary"]

    def test_halt_treatment_infra_failure(self) -> None:
        from gameplan.steps.do_dispatch_batch import DoDispatchBatchStep
        state: dict[str, Any] = {
            "batch_tickets": [("example/project", 1)],
            "dispatch_plan": "noop",
            "dispatch_poll_interval_seconds": 0.05,
            "dispatch_timeout_seconds": 2,
            "dispatch_halt_treatment": "infra-failure",
        }
        outcomes = [{"status": "needs_human", "run_id": "run-h1",
                     "started_at": "2026-09-22T10:00:00+00:00",
                     "ended_at": "2026-09-22T10:00:30+00:00"}]
        factory = _make_factory_with_outcomes(outcomes)
        with mock.patch("subprocess.Popen", side_effect=factory), \
             mock.patch("gameplan.steps.do_dispatch_batch.subprocess.Popen", side_effect=factory):
            result = DoDispatchBatchStep().run(state, profiles=[])
        assert result.outcome == "infra-failure"

    def test_halt_treatment_invalid(self) -> None:
        from gameplan.steps.do_dispatch_batch import DoDispatchBatchStep
        state: dict[str, Any] = {
            "batch_tickets": [("example/project", 1)],
            "dispatch_plan": "noop",
            "dispatch_halt_treatment": "bogus",
        }
        result = DoDispatchBatchStep().run(state, profiles=[])
        assert result.outcome == "failure"
        assert "dispatch_halt_treatment" in result.data["summary"]

    def test_real_failed_still_fails_regardless_of_halt_treatment(self) -> None:
        """Children ending in actual 'failed' (not halted) are
        unaffected by dispatch_halt_treatment — they're never
        counted as halts.
        """
        from gameplan.steps.do_dispatch_batch import DoDispatchBatchStep
        state: dict[str, Any] = {
            "batch_tickets": [("example/project", 1)],
            "dispatch_plan": "noop",
            "dispatch_poll_interval_seconds": 0.05,
            "dispatch_timeout_seconds": 2,
            "dispatch_halt_treatment": "success",
        }
        outcomes = [{"status": "failed", "run_id": "run-f1",
                     "started_at": "2026-09-22T10:00:00+00:00",
                     "ended_at": "2026-09-22T10:00:30+00:00"}]
        factory = _make_factory_with_outcomes(outcomes)
        with mock.patch("subprocess.Popen", side_effect=factory), \
             mock.patch("gameplan.steps.do_dispatch_batch.subprocess.Popen", side_effect=factory):
            result = DoDispatchBatchStep().run(state, profiles=[])
        assert result.outcome == "failure"


class TestStepInfo:
    def test_parameters_listed(self) -> None:
        from gameplan.step_info import step_info
        info = step_info("do_dispatch_batch")
        for key in (
            "batch_tickets", "dispatch_plan", "dispatch_plans_dir",
            "dispatch_profiles_dir", "dispatch_project_dir", "dispatch_db",
            "dispatch_timeout_seconds", "dispatch_poll_interval_seconds",
            "dispatch_status_dir", "dispatch_extra_args",
        ):
            assert key in info.parameters, f"missing parameter {key}"
