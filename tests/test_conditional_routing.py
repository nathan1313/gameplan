"""conditional-routing tests — Edge.condition drives the DAG walk.

Each step type emits outcomes that drive Edge.condition: e.g.
do_jev_classify's pass/fail/high/medium/low or the chosen
choice option id, and do_validate_fix's success/rejected.
Routable outcomes that don't fit a closed enum (like the dynamic
choice option ids of do_jev_classify) still drive routing through
string equality.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from gameplan.plan import Edge, Gameplan, Step


# ------------------------------------------------------------------
# Edge parsing
# ------------------------------------------------------------------

class TestEdgeCondition:
    def test_condition_parses(self) -> None:
        e = Edge.from_yaml({"source": "a", "target": "b", "condition": "trivial"})
        assert e.condition == "trivial"

    def test_condition_defaults_none(self) -> None:
        e = Edge.from_yaml({"source": "a", "target": "b"})
        assert e.condition is None


# ------------------------------------------------------------------
# Runner: conditional routing (real Runner over a real git repo,
# stub steps via the registry)
# ------------------------------------------------------------------

@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "proj"
    repo.mkdir()
    env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
    for args in (
        ["git", "init", "-b", "main"],
        ["git", "config", "user.email", "t@example.com"],
        ["git", "config", "user.name", "test"],
    ):
        subprocess.run(args, cwd=repo, check=True, capture_output=True, env=env)
    (repo / "f.txt").write_text("x")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True, env=env)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True, env=env)
    return repo


def _run_plan(
    tmp_path: Path,
    git_repo: Path,
    plan: Gameplan,
    outcomes: dict[str, str],
) -> tuple[list[str], str]:
    """Run a plan with stub steps (each step id = its own step type
    returning the scripted outcome). Returns (execution log, run status)."""
    from unittest import mock as _mock

    from gameplan.core.sqlite import GameplanDB
    from gameplan.core.state import RunState
    from gameplan.profile_loader import ProfileLoader
    from gameplan.runner import Runner
    from gameplan.step import Step, StepResult, _REGISTRY

    log: list[str] = []

    stubs: dict[str, type[Step]] = {}
    for step_id, outcome in outcomes.items():
        def _make(oid: str = step_id, oc: str = outcome) -> type[Step]:
            class _Stub(Step):
                name = oid

                def run(self, state: dict[str, Any], profiles: list[Any]) -> StepResult:
                    log.append(self.name)
                    return StepResult(outcome=oc, data={"summary": f"{oid} done"})

            return _Stub

        stubs[step_id] = _make()

    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir(exist_ok=True)
    pl = ProfileLoader(profiles_dir)
    db = GameplanDB(tmp_path / "state.db")
    runner = Runner(
        profile_loader=pl, db=db, worktrees_dir=tmp_path / "worktrees",
    )
    with _mock.patch.dict(_REGISTRY, stubs, clear=False):
        run_id = runner.run(
            plan, project="o/r", ticket_id=1, project_dir=git_repo,
            worktree_base="main", skip_lock=True,
        )
    status = db.get_run(run_id).status
    return log, status


def _plan(step_ids: list[str], edges: list[dict[str, Any]]) -> Gameplan:
    return Gameplan(
        name="cond",
        steps=[Step(id=sid, step=sid, profiles=[]) for sid in step_ids],
        edges=[Edge.from_yaml(e) for e in edges],
    )


class TestConditionalRouting:
    def test_trivial_branch_taken(self, tmp_path: Path, git_repo: Path) -> None:
        plan = _plan(
            ["classify", "validate", "ship"],
            [
                {"source": "classify", "target": "validate", "condition": "significant"},
                {"source": "classify", "target": "ship", "condition": "trivial"},
            ],
        )
        log, status = _run_plan(
            tmp_path, git_repo, plan,
            {"classify": "trivial", "validate": "success", "ship": "fixed"},
        )
        assert "validate" not in log
        assert log == ["classify", "ship"]
        assert status == "completed"

    def test_significant_branch_taken(self, tmp_path: Path, git_repo: Path) -> None:
        plan = _plan(
            ["classify", "validate", "ship"],
            [
                {"source": "classify", "target": "validate", "condition": "significant"},
                {"source": "classify", "target": "ship", "condition": "trivial"},
                {"source": "validate", "target": "ship"},
            ],
        )
        log, status = _run_plan(
            tmp_path, git_repo, plan,
            {"classify": "significant", "validate": "success", "ship": "fixed"},
        )
        assert log == ["classify", "validate", "ship"]
        assert status == "completed"

    def test_unconditional_edge_always_activates(self, tmp_path: Path, git_repo: Path) -> None:
        plan = _plan(["a", "b"], [{"source": "a", "target": "b"}])
        log, _ = _run_plan(tmp_path, git_repo, plan, {"a": "trivial", "b": "success"})
        assert log == ["a", "b"]

    def test_no_matching_edge_ends_branch(self, tmp_path: Path, git_repo: Path) -> None:
        plan = _plan(
            ["classify", "validate"],
            [{"source": "classify", "target": "validate", "condition": "significant"}],
        )
        log, status = _run_plan(
            tmp_path, git_repo, plan,
            # A SUCCESS outcome with no matching edge: the branch
            # ends cleanly (unknown/failure outcomes would halt
            # instead — routing only happens on successful steps).
            {"classify": "trivial", "validate": "success"},
        )
        assert "validate" not in log
        assert status == "completed"


# ------------------------------------------------------------------
# do_jev_classify — routable outcomes via TypeSafe AI Jev
# ------------------------------------------------------------------

class TestJevClassifyRouting:
    """do_jev_classify returns outcomes that drive Edge.condition:
    noul → "pass"/"fail", choice → the chosen option id,
    score → "high"/"medium"/"low".

    The HTTP client is mocked at `gameplan.jev.urllib.request.urlopen`
    so tests don't hit the real API. The api key is set via
    monkeypatch because JevClient.from_env() reads os.environ at call
    time, not at construction time.
    """

    def _patch_urlopen(
        self,
        monkeypatch: pytest.MonkeyPatch,
        payload: dict[str, Any],
    ) -> None:
        """Install a fake urlopen that returns `payload` as JSON."""
        import json

        body = json.dumps(payload).encode("utf-8")

        class _R:
            def read(self) -> bytes:
                return body

            def __enter__(self) -> "_R":
                return self

            def __exit__(self, *exc: Any) -> bool:
                return False

        monkeypatch.setattr(
            "gameplan.jev.urllib.request.urlopen",
            lambda req, timeout=None: _R(),
        )

    def _state(
        self,
        *,
        question_type: str,
        instructions: str = "Classify this.",
        criteria: dict[str, str | None] | None = None,
        levels: list[str] | None = None,
        threshold: float = 0.5,
    ) -> dict[str, Any]:
        """Build a minimal state for a jev_classify call."""
        s: dict[str, Any] = {
            "jev_state": "the input to classify",
            "jev_question_type": question_type,
            "jev_instructions": instructions,
            "jev_threshold": threshold,
        }
        if criteria is not None:
            s["jev_criteria"] = criteria
        if levels is not None:
            s["jev_levels"] = levels
        return s

    def test_noul_pass_routes_to_pass_outcome(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """noul >= threshold → outcome 'pass'; DAG can branch on it."""
        from gameplan.steps.do_jev_classify import DoJevClassifyStep

        monkeypatch.setenv("TYPESAFE_API_KEY", "tk_test")
        self._patch_urlopen(monkeypatch, {
            "model": "jev-latest",
            "answers": {"main": {"type": "noul", "noul": 0.92, "confidence": 0.88}},
            "usage": {"input_tokens": 100, "output_tokens": 4},
        })
        result = DoJevClassifyStep().run(
            self._state(question_type="noul", threshold=0.5), profiles=[],
        )
        assert result.outcome == "pass"
        assert result.question_type == "noul"
        assert result.score == 0.92
        assert result.confidence == 0.88
        assert result.error is None
        assert result.cost_usd > 0  # token usage attributed

    def test_noul_fail_routes_to_fail_outcome(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """noul < threshold → outcome 'fail'."""
        from gameplan.steps.do_jev_classify import DoJevClassifyStep

        monkeypatch.setenv("TYPESAFE_API_KEY", "tk_test")
        self._patch_urlopen(monkeypatch, {
            "model": "jev-latest",
            "answers": {"main": {"type": "noul", "noul": 0.12, "confidence": 0.7}},
            "usage": {"input_tokens": 50, "output_tokens": 3},
        })
        result = DoJevClassifyStep().run(
            self._state(question_type="noul", threshold=0.5), profiles=[],
        )
        assert result.outcome == "fail"
        assert result.score == 0.12

    def test_choice_routes_to_chosen_option_as_outcome(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Choice outcome is the chosen option id (the routing string)."""
        from gameplan.steps.do_jev_classify import DoJevClassifyStep

        monkeypatch.setenv("TYPESAFE_API_KEY", "tk_test")
        self._patch_urlopen(monkeypatch, {
            "model": "jev-latest",
            "answers": {
                "main": {
                    "type": "choice",
                    "choice": "billing",
                    "probabilities": {"billing": 0.7, "auth": 0.2, "ui": 0.1},
                    "confidence": 0.7,
                },
            },
            "usage": {"input_tokens": 200, "output_tokens": 5},
        })
        result = DoJevClassifyStep().run(
            self._state(
                question_type="choice",
                criteria={"billing": "Stripe / payouts", "auth": "Login", "ui": "Visual"},
            ),
            profiles=[],
        )
        assert result.outcome == "billing"
        assert result.choice == "billing"
        assert result.probabilities is not None
        assert result.probabilities["billing"] == 0.7

    def test_score_high_when_score_above_threshold(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """score >= 0.66 → outcome 'high'."""
        from gameplan.steps.do_jev_classify import DoJevClassifyStep

        monkeypatch.setenv("TYPESAFE_API_KEY", "tk_test")
        self._patch_urlopen(monkeypatch, {
            "model": "jev-latest",
            "answers": {
                "main": {
                    "type": "score",
                    "score": 0.78,
                    "probabilities": {"low": 0.05, "medium": 0.15, "high": 0.80},
                    "confidence": 0.80,
                },
            },
            "usage": {"input_tokens": 60, "output_tokens": 3},
        })
        result = DoJevClassifyStep().run(
            self._state(
                question_type="score",
                levels=["low", "medium", "high"],
            ),
            profiles=[],
        )
        assert result.outcome == "high"
        assert result.score == 0.78

    def test_score_low_when_score_below_threshold(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """score < 0.33 → outcome 'low'."""
        from gameplan.steps.do_jev_classify import DoJevClassifyStep

        monkeypatch.setenv("TYPESAFE_API_KEY", "tk_test")
        self._patch_urlopen(monkeypatch, {
            "model": "jev-latest",
            "answers": {
                "main": {"type": "score", "score": 0.10, "confidence": 0.6},
            },
            "usage": {"input_tokens": 30, "output_tokens": 2},
        })
        result = DoJevClassifyStep().run(
            self._state(question_type="score", levels=["low", "medium", "high"]),
            profiles=[],
        )
        assert result.outcome == "low"
        assert result.score == 0.10

    def test_jev_error_yields_infra_failure_outcome(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Any JevError (e.g. server 503) → outcome 'infra-failure'.

        Conservative-on-failure: never fake a verdict on a transport
        error. The summary + error fields tell the operator what
        happened.
        """
        import urllib.error
        from io import BytesIO

        from gameplan.steps.do_jev_classify import DoJevClassifyStep

        monkeypatch.setenv("TYPESAFE_API_KEY", "tk_test")

        def _urlopen(req: Any, timeout: Any = None) -> Any:
            raise urllib.error.HTTPError(
                url="https://api.typesafe.ai/v1/systemone",
                code=503,
                msg="Service Unavailable",
                hdrs={},  # type: ignore[arg-type]
                fp=BytesIO(b'{"error":"overloaded"}'),
            )

        # Stub out the retry sleep so the test doesn't wait 1s.
        monkeypatch.setattr("gameplan.jev.time.sleep", lambda s: None)
        monkeypatch.setattr("gameplan.jev.urllib.request.urlopen", _urlopen)

        result = DoJevClassifyStep().run(
            self._state(question_type="noul"), profiles=[],
        )
        assert result.outcome == "infra-failure"
        assert result.error is not None
        assert "503" in result.error or "Jev" in result.summary

    def test_jev_call_with_no_api_key_raises_clear_error(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Missing TYPESAFE_API_KEY → 'infra-failure' with a clear message.

        The step never raises on a config error; it converts to a
        routable outcome so the runner can decide how to handle it.
        """
        from gameplan.steps.do_jev_classify import DoJevClassifyStep

        monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
        result = DoJevClassifyStep().run(
            self._state(question_type="noul"), profiles=[],
        )
        assert result.outcome == "infra-failure"
        assert result.error is not None
        assert "TYPESAFE_API_KEY" in result.error

    def test_missing_required_state_fields_yields_infra_failure(self) -> None:
        """Required fields (question_type, instructions, state) → infra-failure."""
        from gameplan.steps.do_jev_classify import DoJevClassifyStep

        result = DoJevClassifyStep().run(
            {"jev_state": "x"},  # missing question_type, instructions
            profiles=[],
        )
        assert result.outcome == "infra-failure"
        assert result.error is not None
        assert "question_type" in result.error
