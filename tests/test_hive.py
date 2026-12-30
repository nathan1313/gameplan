"""Hive profile tests — schema (profile.py) and execution (hermes.py).

Execution tests stub HERMES_BINARY with a shell script that records
its query-file contents per invocation and emits a canned answer +
session_id, so we can assert: worker prompts carry role lines, the
manager prompt contains labeled worker outputs, costs sum, and the
failure policies hold.
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Any

import pytest

from gameplan.hermes import run_hermes_chat
from gameplan.profile import HiveConfig, HiveWorker, Profile


# ------------------------------------------------------------------
# schema
# ------------------------------------------------------------------

def _write_profile(dir_path: Path, name: str, body: str) -> Path:
    p = dir_path / f"{name}.yaml"
    p.write_text(body)
    return p


HIVE_YAML = """\
name: my-hive
hive:
  manager: manager-prof
  workers:
    - profile: worker-a
      role: implementer
    - profile: worker-b
      role: skeptic
system_prompt: |
  You manage the hive. End with OUTCOME: <word>.
prompt_template: |
  Fix {{state.issue.title}}.
"""

PLAIN_YAML = """\
name: plain
model:
  provider: minimax
  id: MiniMax-M3
system_prompt: sys
prompt_template: tpl
"""


class TestHiveSchema:
    def test_hive_profile_parses(self, tmp_path: Path) -> None:
        p = _write_profile(tmp_path, "my-hive", HIVE_YAML)
        prof = Profile.from_yaml(p)
        assert prof.hive is not None
        assert prof.hive.manager == "manager-prof"
        assert [(w.profile, w.role) for w in prof.hive.workers] == [
            ("worker-a", "implementer"),
            ("worker-b", "skeptic"),
        ]

    def test_hive_profile_validates_without_model(self, tmp_path: Path) -> None:
        p = _write_profile(tmp_path, "my-hive", HIVE_YAML)
        assert Profile.from_yaml(p).validate() == []

    def test_hive_without_workers_is_invalid(self, tmp_path: Path) -> None:
        p = _write_profile(
            tmp_path, "h", HIVE_YAML.replace(
                "  workers:\n    - profile: worker-a\n      role: implementer\n    - profile: worker-b\n      role: skeptic\n",
                "",
            )
        )
        errors = Profile.from_yaml(p).validate()
        assert any("at least one worker" in e for e in errors)

    def test_hive_without_manager_is_invalid(self, tmp_path: Path) -> None:
        p = _write_profile(tmp_path, "h", HIVE_YAML.replace("manager: manager-prof", ""))
        errors = Profile.from_yaml(p).validate()
        assert any("hive.manager" in e for e in errors)

    def test_plain_profile_still_requires_model(self, tmp_path: Path) -> None:
        p = _write_profile(tmp_path, "p", "name: p\nsystem_prompt: s\nprompt_template: t\n")
        errors = Profile.from_yaml(p).validate()
        assert any("model.provider" in e for e in errors)

    def test_hive_round_trip(self, tmp_path: Path) -> None:
        p = _write_profile(tmp_path, "my-hive", HIVE_YAML)
        prof = Profile.from_yaml(p)
        reparsed = Profile.from_yaml(_write_profile(tmp_path, "rt", prof.to_yaml()))
        assert reparsed.hive is not None
        assert reparsed.hive.manager == "manager-prof"
        assert [(w.profile, w.role) for w in reparsed.hive.workers] == [
            ("worker-a", "implementer"),
            ("worker-b", "skeptic"),
        ]

    def test_non_hive_profile_has_no_hive(self, tmp_path: Path) -> None:
        p = _write_profile(tmp_path, "plain", PLAIN_YAML)
        assert Profile.from_yaml(p).hive is None


# ------------------------------------------------------------------
# execution
# ------------------------------------------------------------------

WORKER_A_YAML = """\
name: worker-a
model:
  provider: minimax
  id: MiniMax-M3
system_prompt: worker A flavor
prompt_template: unused
"""

WORKER_B_YAML = """\
name: worker-b
model:
  provider: kimi-for-coding
  id: kimi-k3
system_prompt: worker B flavor
prompt_template: unused
"""

MANAGER_YAML = """\
name: manager-prof
model:
  provider: minimax
  id: MiniMax-M3
system_prompt: manager member flavor
prompt_template: unused
"""


@pytest.fixture()
def member_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A profiles dir with the three member profiles, wired into the
    loader via a patched default."""
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    _write_profile(profiles, "worker-a", WORKER_A_YAML)
    _write_profile(profiles, "worker-b", WORKER_B_YAML)
    _write_profile(profiles, "manager-prof", MANAGER_YAML)

    from gameplan import profile_loader

    monkeypatch.setattr(profile_loader, "DEFAULT_PROFILES_DIR", profiles)

    class _Loader(profile_loader.ProfileLoader):
        def __init__(self) -> None:  # type: ignore[override]
            super().__init__(profiles)

    monkeypatch.setattr("gameplan.hermes.ProfileLoader", _Loader, raising=False)
    # hermes.py imports ProfileLoader inside _run_hive from the module
    monkeypatch.setattr(profile_loader, "ProfileLoader", _Loader)
    return profiles


@pytest.fixture()
def stub_hermes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A hermes stub that records each query-file's contents keyed by
    PID (concurrency-safe — workers run in parallel) and answers with
    a role-aware canned response plus an OUTCOME line."""
    log_dir = tmp_path / "hermes-log"
    log_dir.mkdir()
    script = tmp_path / "hermes-stub"
    script.write_text(
        "#!/bin/bash\n"
        "qf=\"\"\n"
        "while [ $# -gt 0 ]; do\n"
        "  if [ \"$1\" = \"--query-file\" ]; then shift; qf=\"$1\"; fi\n"
        "  shift\n"
        "done\n"
        f"cp \"$qf\" \"{log_dir}/$$.prompt\"\n"
        "if grep -q 'MANAGER of this hive' \"$qf\"; then\n"
        "  printf 'MANAGER ANSWER\\n'\n"
        "else\n"
        "  printf 'WORKER ANSWER\\n'\n"
        "fi\n"
        "printf 'OUTCOME: fixed\\n'\n"
        "printf 'session_id: sess-%s\\n' \"$$\" 1>&2\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setattr("gameplan.hermes.HERMES_BINARY", str(script))
    return log_dir


def _hive_profile(name: str = "my-hive") -> Profile:
    return Profile(
        name=name,
        model_provider="",
        model_id="",
        system_prompt="HIVE CONTRACT: end with OUTCOME: fixed.",
        prompt_template="unused",
        hive=HiveConfig(
            manager="manager-prof",
            workers=[
                HiveWorker(profile="worker-a", role="implementer"),
                HiveWorker(profile="worker-b", role="skeptic"),
            ],
        ),
    )


def _read_prompts(log_dir: Path) -> list[str]:
    return [p.read_text() for p in sorted(log_dir.glob("*.prompt"))]


class TestHiveExecution:
    def test_delegated_workers_run_with_role_line_and_manager_synthesizes(
        self, member_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from gameplan import hermes as hermes_mod

        hive = _ScriptedHive(monkeypatch, [
            "DELEGATE: worker-a\nTASK: FIX THE THING\n\nDELEGATE: worker-b\nTASK: FIX THE THING",
            "FINAL: synthesized",
        ])
        result = hermes_mod._run_hive(_hive_profile(), "FIX THE THING", None, 900)

        a = hive.worker_calls("worker-a")
        b = hive.worker_calls("worker-b")
        assert len(a) == 1 and len(b) == 1
        assert "hive: implementer" in a[0]["prompt"]
        assert "hive: skeptic" in b[0]["prompt"]
        # The manager's turn-2 prompt saw both labeled outputs.
        second_mgr = hive.manager_calls()[1]["prompt"]
        assert "implementer (worker-a)" in second_mgr or "worker-a output" in second_mgr
        assert "worker-b output" in second_mgr
        assert result.summary == "synthesized"

    def test_manager_skips_unneeded_worker(
        self, member_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from gameplan import hermes as hermes_mod

        hive = _ScriptedHive(monkeypatch, ["FINAL: trivial ticket, no workers needed"])
        result = hermes_mod._run_hive(_hive_profile(), "FIX THE THING", None, 900)
        assert hive.worker_calls("worker-a") == []
        assert hive.worker_calls("worker-b") == []
        assert len(hive.manager_calls()) == 1
        assert result.summary == "trivial ticket, no workers needed"
        # Only the manager turn was paid for.
        assert result.cost_usd == pytest.approx(0.1)

    def test_mid_loop_first_delegation_of_a_worker(
        self, member_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The research question only surfaces after implementation:
        worker-b (skeptic) fires for the first time in round 2."""
        from gameplan import hermes as hermes_mod

        hive = _ScriptedHive(monkeypatch, [
            "DELEGATE: worker-a\nTASK: implement the fix",
            "DELEGATE: worker-b\nTASK: the fix touches parsing — verify edge cases",
            "FINAL: done",
        ])
        result = hermes_mod._run_hive(_hive_profile(), "X", None, 900)
        a = hive.worker_calls("worker-a")
        b = hive.worker_calls("worker-b")
        assert len(a) == 1 and len(b) == 1
        assert b[0]["resume"] is None  # first-ever firing starts b's session
        assert "verify edge cases" in b[0]["prompt"]
        assert "hive: skeptic" in b[0]["prompt"]  # role line on delegations
        assert result.summary == "done"

    def test_result_comes_from_final_turn_with_transcript(
        self, member_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from gameplan import hermes as hermes_mod

        _ = _ScriptedHive(monkeypatch, [
            "DELEGATE: worker-a\nTASK: go",
            "FINAL: the answer",
        ])
        result = hermes_mod._run_hive(_hive_profile(), "X", None, 900)
        assert result.summary == "the answer"
        assert result.session_id == "mgr-sess"
        assert "--- hive transcript ---" in result.raw_output
        assert "implementer (worker-a)" in result.raw_output

    def test_nested_hive_member_is_reported_to_manager(
        self, member_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from gameplan import hermes as hermes_mod

        # Make worker-a a hive itself: pre-validation fails for it,
        # worker-b is fine, so the hive proceeds and the manager
        # sees the unavailable note when it delegates to worker-a.
        (member_dir / "worker-a.yaml").write_text(HIVE_YAML.replace("name: my-hive", "name: worker-a"))
        hive = _ScriptedHive(monkeypatch, [
            "DELEGATE: worker-a\nTASK: go",
            "FINAL: ok",
        ])
        result = hermes_mod._run_hive(_hive_profile(), "X", None, 900)
        assert hive.worker_calls("worker-a") == []  # never actually invoked
        assert "nested hive" in hive.manager_calls()[1]["prompt"]
        assert result.summary == "ok"

    def test_all_workers_failed_skips_manager(
        self, member_dir: Path, stub_hermes: Path
    ) -> None:
        hive = _hive_profile()
        hive.hive = HiveConfig(
            manager="manager-prof",
            workers=[HiveWorker(profile="no-such-a"), HiveWorker(profile="no-such-b")],
        )
        result = run_hermes_chat(hive, "X")
        assert result.outcome == "infra-failure"
        assert result.error == "hive-workers-failed"
        assert _read_prompts(stub_hermes) == []  # no hermes calls at all

    def test_missing_manager_is_infra_failure(
        self, member_dir: Path, stub_hermes: Path
    ) -> None:
        hive = _hive_profile()
        hive.hive = HiveConfig(
            manager="no-such-manager",
            workers=[HiveWorker(profile="worker-a", role="implementer")],
        )
        result = run_hermes_chat(hive, "X")
        assert result.outcome == "infra-failure"
        assert result.error == "hive-manager-unavailable"
        # Manager-first: nothing ran at all.
        assert _read_prompts(stub_hermes) == []

    def test_cost_sums_across_all_turns(
        self, member_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from gameplan import hermes as hermes_mod

        def fake_run(profile: Any, prompt: str, cwd: Any, timeout: int, **kw: Any) -> Any:
            # The manager call profile carries the protocol in its
            # system prompt; workers carry their own flavor.
            is_manager = "MANAGER of this hive" in getattr(profile, "system_prompt", "")
            if is_manager and "Decide which of your workers" in prompt:
                answer = "DELEGATE: worker-a\nTASK: x\n\nDELEGATE: worker-b\nTASK: y"
            elif is_manager:
                answer = "FINAL: done"
            else:
                answer = "worker output"
            return hermes_mod.HermesResult(
                outcome="fixed",
                summary=answer,
                cost_usd=0.5 if is_manager else 0.1,
                session_id="s",
                raw_output=answer,
            )

        monkeypatch.setattr(hermes_mod, "run_hermes_chat", fake_run)
        # Bypass the top-level dispatch by calling _run_hive directly.
        result = hermes_mod._run_hive(_hive_profile(), "X", None, 900)
        # 0.5 (turn 1) + 0.1 + 0.1 (delegated workers) + 0.5 (turn 2)
        assert result.cost_usd == pytest.approx(1.2)
        assert result.summary == "done"


# ------------------------------------------------------------------
# manager loop
# ------------------------------------------------------------------

from gameplan.hermes import _parse_manager_directives  # noqa: E402


class TestDirectiveParser:
    def test_single_delegation(self) -> None:
        text = "Let me get more work.\n\nDELEGATE: worker-a\nTASK: fix point 2 from your last attempt\n"
        delegations, final = _parse_manager_directives(text)
        assert final is None
        assert delegations == [("worker-a", "fix point 2 from your last attempt")]

    def test_multiple_delegations(self) -> None:
        text = "DELEGATE: worker-a\nTASK: do A\n\nDELEGATE: worker-b\nTASK: do B\nmore B detail"
        delegations, final = _parse_manager_directives(text)
        assert final is None
        assert delegations == [("worker-a", "do A"), ("worker-b", "do B\nmore B detail")]

    def test_final_same_line(self) -> None:
        delegations, final = _parse_manager_directives("FINAL: the answer is 42")
        assert delegations == []
        assert final == "the answer is 42"

    def test_final_next_line(self) -> None:
        delegations, final = _parse_manager_directives("FINAL:\nline one\nline two\n")
        assert final == "line one\nline two"

    def test_parse_miss_is_final(self) -> None:
        delegations, final = _parse_manager_directives("just prose, no markers")
        assert delegations == []
        assert final == "just prose, no markers"

    def test_delegate_without_task_marker(self) -> None:
        delegations, final = _parse_manager_directives("DELEGATE: worker-a\nbare instructions")
        assert delegations == [("worker-a", "bare instructions")]


class _ScriptedHive:
    """A stateful fake run_hermes_chat that plays scripted manager
    answers and records every call (including resume_session)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, manager_script: list[str]):
        from gameplan import hermes as hermes_mod

        self.calls: list[dict[str, Any]] = []
        self._script = manager_script
        self._manager_calls = 0

        def fake(profile: Any, prompt: str, cwd: Any, timeout: int,
                 resume_session: Any = None, **kw: Any) -> Any:
            is_manager = "MANAGER of this hive" in getattr(profile, "system_prompt", "")
            self.calls.append({
                "manager": is_manager,
                "profile": getattr(profile, "name", ""),
                "prompt": prompt,
                "resume": resume_session,
            })
            if is_manager:
                idx = min(self._manager_calls, len(self._script) - 1)
                self._manager_calls += 1
                answer = self._script[idx]
                return hermes_mod.HermesResult(
                    outcome="fixed", summary=answer, cost_usd=0.1,
                    session_id="mgr-sess", raw_output=answer,
                )
            name = getattr(profile, "name", "worker")
            return hermes_mod.HermesResult(
                outcome="fixed", summary=f"{name} output", cost_usd=0.1,
                session_id=f"sess-{name}", raw_output=f"{name} output",
            )

        monkeypatch.setattr(hermes_mod, "run_hermes_chat", fake)

    def manager_calls(self) -> list[dict[str, Any]]:
        return [c for c in self.calls if c["manager"]]

    def worker_calls(self, name: str) -> list[dict[str, Any]]:
        return [c for c in self.calls if not c["manager"] and c["profile"] == name]


class TestHiveVerdict:
    """The manager's VERDICT on the FINAL answer decides the hive
    outcome (verdict.py)."""

    def test_final_verdict_rejected_maps_to_cannot_fix(
        self, member_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from gameplan import hermes as hermes_mod

        _ScriptedHive(monkeypatch, [
            "FINAL: the work does not satisfy the task\nVERDICT: REJECTED",
        ])
        result = hermes_mod._run_hive(_hive_profile(), "X", None, 900)
        assert result.outcome == "cannot-fix"  # real verdict, no retry

    def test_final_verdict_verified_maps_to_fixed(
        self, member_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from gameplan import hermes as hermes_mod

        _ScriptedHive(monkeypatch, [
            "FINAL: shipped it\nVERDICT: VERIFIED",
        ])
        result = hermes_mod._run_hive(_hive_profile(), "X", None, 900)
        assert result.outcome == "fixed"

    def test_no_verdict_keeps_turn_outcome(
        self, member_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from gameplan import hermes as hermes_mod

        _ScriptedHive(monkeypatch, [
            "FINAL: synthesized answer\nOUTCOME: fixed",
        ])
        result = hermes_mod._run_hive(_hive_profile(), "X", None, 900)
        assert result.outcome == "fixed"  # unchanged pre-verdict behavior

    def test_manager_protocol_teaches_the_verdict_line(self) -> None:
        from gameplan.hermes import _MANAGER_PROTOCOL

        assert "VERDICT: VERIFIED" in _MANAGER_PROTOCOL
        assert "VERDICT: REJECTED" in _MANAGER_PROTOCOL


class TestManagerLoop:
    def test_delegate_then_final_resumes_worker_session(
        self, member_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from gameplan import hermes as hermes_mod

        hive = _ScriptedHive(monkeypatch, [
            "DELEGATE: worker-a\nTASK: first pass at the fix",
            "DELEGATE: worker-a\nTASK: fix point 2 from your last attempt",
            "FINAL: synthesized answer\nOUTCOME: fixed",
        ])
        result = hermes_mod._run_hive(_hive_profile(), "X", None, 900)

        a_calls = hive.worker_calls("worker-a")
        assert len(a_calls) == 2  # first delegation + the re-delegation
        assert a_calls[0]["resume"] is None  # first firing starts the session
        assert a_calls[1]["resume"] == "sess-worker-a"  # re-delegation resumes it
        assert "fix point 2" in a_calls[1]["prompt"]
        assert hive.worker_calls("worker-b") == []  # never delegated
        assert len(hive.manager_calls()) == 3
        assert result.summary == "synthesized answer\nOUTCOME: fixed"
        # Manager turns thread the manager session.
        assert hive.manager_calls()[1]["resume"] == "mgr-sess"
        assert hive.manager_calls()[2]["resume"] == "mgr-sess"

    def test_parallel_delegations_in_one_turn(
        self, member_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from gameplan import hermes as hermes_mod

        hive = _ScriptedHive(monkeypatch, [
            "DELEGATE: worker-a\nTASK: tighten A\n\nDELEGATE: worker-b\nTASK: check B",
            "FINAL: done",
        ])
        result = hermes_mod._run_hive(_hive_profile(), "X", None, 900)

        assert len(hive.worker_calls("worker-a")) == 1
        assert len(hive.worker_calls("worker-b")) == 1
        # The follow-up manager turn saw BOTH new outputs.
        second_mgr = hive.manager_calls()[1]["prompt"]
        assert "worker-a output" in second_mgr
        assert "worker-b output" in second_mgr
        assert result.summary == "done"

    def test_parse_miss_finalizes_after_one_turn(
        self, member_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from gameplan import hermes as hermes_mod

        hive = _ScriptedHive(monkeypatch, ["a plain answer with no markers"])
        result = hermes_mod._run_hive(_hive_profile(), "X", None, 900)
        assert len(hive.manager_calls()) == 1
        assert result.summary == "a plain answer with no markers"

    def test_round_cap_forces_synthesis(
        self, member_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from gameplan import hermes as hermes_mod

        hive = _ScriptedHive(monkeypatch, [
            "DELEGATE: worker-a\nTASK: again",  # turn 1
            "DELEGATE: worker-a\nTASK: again",  # turn 2
            "FINAL: forced synthesis",          # forced turn
        ])
        profile = _hive_profile()
        profile.hive = HiveConfig(
            manager="manager-prof",
            workers=[
                HiveWorker(profile="worker-a", role="implementer"),
                HiveWorker(profile="worker-b", role="skeptic"),
            ],
            max_rounds=2,
        )
        result = hermes_mod._run_hive(profile, "X", None, 900)
        # 2 looped turns + 1 forced turn.
        assert len(hive.manager_calls()) == 3
        assert "round limit" in hive.manager_calls()[2]["prompt"]
        assert result.summary == "forced synthesis"

    def test_unknown_delegate_target_does_not_crash(
        self, member_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from gameplan import hermes as hermes_mod

        _ = _ScriptedHive(monkeypatch, [
            "DELEGATE: nobody\nTASK: hi",
            "FINAL: ok",
        ])
        result = hermes_mod._run_hive(_hive_profile(), "X", None, 900)
        assert result.summary == "ok"
        assert "not a hive worker" in result.raw_output
