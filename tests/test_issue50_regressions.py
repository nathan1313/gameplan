"""Regression tests for issue #50 — the pilot root-cause chain.

Covers the defects that made four consecutive live pilot runs fail
deterministically:
- RC3: step attempts must persist to SQLite (observability)
- RC4: cost_ledger must get a row per attempt
- RC5: the runner must set expected_branch before any step runs
- RC2: hermes output parsing must extract BRANCH case-insensitively
- RC1: the validator prompt must render with real repo / issue /
  branch / previous_failures — never literal {{state.*}} placeholders

Each test names the RC it guards.
"""

from __future__ import annotations

from pathlib import Path
from unittest import mock

import pytest

from gameplan.core.sqlite import GameplanDB
from gameplan.plan import Gameplan
from gameplan.profile import Profile
from gameplan.profile_loader import ProfileLoader
from gameplan.runner import Runner
from gameplan.step import Step, StepResult, step


@pytest.fixture
def tmp_run_state(tmp_path):
    db = GameplanDB(tmp_path / "state.db")
    worktrees_dir = tmp_path / "worktrees"
    worktrees_dir.mkdir()
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    (profiles_dir / "p.yaml").write_text("""\
name: p
model:
  provider: t
  id: m
system_prompt: s
prompt_template: t
budget_usd: 0.01
""")
    return db, worktrees_dir, ProfileLoader(profiles_dir)


def _run_plan(db, worktrees_dir, pl, step_yaml):
    plans_dir = worktrees_dir.parent / "plans"
    plans_dir.mkdir(exist_ok=True)
    (plans_dir / "test.yaml").write_text(step_yaml)
    plan = Gameplan.from_yaml(plans_dir / "test.yaml")
    runner = Runner(profile_loader=pl, db=db, worktrees_dir=worktrees_dir)
    with mock.patch("gameplan.runner.Worktree") as mw, \
         mock.patch("gameplan.runner.Lockfile") as ml:
        # Worktree.branch must be a real string: the runner derives
        # expected_branch from it (issue #50 RC5).
        mw.return_value = mock.MagicMock()
        mw.return_value.branch = "iacp/autofix-573-abcd12"
        ml.return_value = mock.MagicMock()
        run_id = runner.run(plan, project="example/project",
                            ticket_id=573, project_dir="/tmp")
    return run_id


# --- RC3: every attempt persists to step_results ---

def test_rc3_step_results_persisted_including_retries(tmp_run_state):
    db, worktrees_dir, pl = tmp_run_state

    attempts = {"n": 0}

    @step
    class FlakyStep(Step):
        name = "test50_flaky"

        def run(self, state, profiles):
            attempts["n"] += 1
            if attempts["n"] == 1:
                return StepResult.failure(error="first attempt fails")
            return StepResult.success(outcome="fixed", branch="b",
                                      summary="worked on retry")

    run_id = _run_plan(db, worktrees_dir, pl, """\
name: test
steps:
  - id: flaky
    step: test50_flaky
    profiles: [p]
    max_attempts: 2
    retry_on: [failed]
""")

    rows = db.list_step_results(run_id)
    assert len(rows) == 2, f"expected 2 attempt rows, got {len(rows)}"
    assert rows[0]["attempt"] == 1
    assert rows[1]["attempt"] == 2
    assert rows[1]["outcome"] == "success" or rows[1]["outcome"] == "fixed"
    # The successful attempt's branch must be persisted
    assert rows[1]["branch"] == "b"


# --- RC4: cost ledger gets a row per attempt ---

def test_rc4_cost_ledger_rows_written(tmp_run_state):
    db, worktrees_dir, pl = tmp_run_state

    @step
    class CheapStep(Step):
        name = "test50_cheap"

        def run(self, state, profiles):
            return StepResult.success(outcome="fixed", cost_usd=0.0)

    run_id = _run_plan(db, worktrees_dir, pl, """\
name: test
steps:
  - id: cheap
    step: test50_cheap
    profiles: [p]
""")

    with db._conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*), profile FROM cost_ledger WHERE run_id = ?",
            (run_id,),
        ).fetchone()
    assert row[0] >= 1, "cost_ledger must have at least one row per attempt"
    assert row[1] == "p"  # attributed to the step's profile, not a guess


# --- RC5: expected_branch is set by the runner and visible to steps ---

def test_rc5_expected_branch_reaches_step_state(tmp_run_state):
    db, worktrees_dir, pl = tmp_run_state

    seen = {}

    @step
    class BranchProbe(Step):
        name = "test50_branch_probe"

        def run(self, state, profiles):
            seen["expected_branch"] = state.get("expected_branch")
            return StepResult.success(outcome="fixed")

    run_id = _run_plan(db, worktrees_dir, pl, """\
name: test
steps:
  - id: probe
    step: test50_branch_probe
    profiles: [p]
""")

    # expected_branch must be the WORKTREE's branch — the single
    # source of truth. An earlier iteration invented a separate
    # gameplan/<ticket>-<run_id> name, which contradicted the branch
    # the worktree actually checked out and led the coder to
    # hallucinate (run b9335d5a).
    assert seen["expected_branch"] == "iacp/autofix-573-abcd12"


# --- RC2: branch extraction is case-insensitive ---

def test_rc2_branch_extracted_from_uppercase_field():
    from gameplan.hermes import _parse_output

    answer = (
        "I did the work.\n\n"
        "OUTCOME: fixed\n"
        "SUMMARY: did the thing\n"
        "FILES: a.py\n"
        "BRANCH: gameplan/596-deadbeef\n"
    )
    result = _parse_output(stdout=answer, stderr="session_id: abc", duration_s=1.0)
    assert result.branch == "gameplan/596-deadbeef"
    assert result.outcome == "fixed"


def test_rc2_branch_none_literal_maps_to_none():
    from gameplan.hermes import _parse_output

    answer = "OUTCOME: cannot-fix\nSUMMARY: blocked\nBRANCH: none\n"
    result = _parse_output(stdout=answer, stderr="", duration_s=0.5)
    assert result.branch is None


def test_rc2_last_branch_mention_wins():
    """Prose mentions of 'branch' earlier must not shadow the
    structured BRANCH: line at the end of the report."""
    from gameplan.hermes import _parse_output

    answer = (
        "I noticed the branch: origin/main was behind.\n"
        "So I committed my work.\n\n"
        "OUTCOME: fixed\n"
        "BRANCH: gameplan/596-cafebabe\n"
    )
    result = _parse_output(stdout=answer, stderr="", duration_s=0.5)
    assert result.branch == "gameplan/596-cafebabe"


def test_infra_error_text_classified_as_infra_failure():
    """hermes surfaces API/transport failures as the answer text with
    rc 0/1. Those must classify as infra-failure, not unknown — the
    run record has to distinguish 'model rejected' from 'network
    down' (pilot run 4ec5e72e recorded 3x unknown for a minimax
    outage)."""
    from gameplan.hermes import _parse_output

    answer = "API call failed after 3 retries: Connection error.\n"
    result = _parse_output(stdout=answer, stderr="", duration_s=12.0)
    assert result.outcome == "infra-failure"


def test_infra_marker_does_not_override_explicit_outcome():
    """A real answer that merely mentions a connection error in prose
    but carries a structured OUTCOME line keeps the structured
    outcome."""
    from gameplan.hermes import _parse_output

    answer = (
        "I worked around a connection error in the test fixture.\n\n"
        "OUTCOME: fixed\n"
        "BRANCH: gameplan/1-x\n"
    )
    result = _parse_output(stdout=answer, stderr="", duration_s=1.0)
    assert result.outcome == "fixed"


# --- RC1: validator prompt renders with real context ---

def _validator_profile() -> Profile:
    return Profile(
        name="v",
        model_provider="t",
        model_id="m",
        system_prompt="sys",
        prompt_template=(
            "REPO: {{state.repo}}\n"
            "ISSUE: #{{state.issue_number}}\n"
            "TITLE: {{state.issue.title}}\n"
            "BRANCH UNDER REVIEW: {{state.branch}}\n"
            "Coder said: {{state.coder_summary}}\n"
            "Prior failures: {{state.previous_failures}}\n"
        ),
    )


def test_rc1_validator_prompt_receives_full_context(monkeypatch):
    """The validator step must pass repo, issue_number, branch, and
    previous_failures so the template never renders placeholders."""
    from gameplan.hermes import HermesResult
    from gameplan.steps.do_validate_fix import DoValidateFixStep

    captured = {}

    def fake_run_hermes_chat(profile, user_prompt, cwd=None, timeout=900):
        captured["prompt"] = user_prompt
        return HermesResult(outcome="verified", summary="ok")

    monkeypatch.setattr("gameplan.hermes.run_hermes_chat", fake_run_hermes_chat)

    step = DoValidateFixStep()
    result = step.run(
        state={
            "project": "example/project",
            "ticket_id": 596,
            "title": "Fix the thing",
            "body": "Body text",
            "branch": "gameplan/596-deadbeef",
            "coder_summary": "I changed x",
            "failures": [{"step": "do_validate_fix", "attempt": 1,
                          "summary": "could not find diff"}],
            "worktree_path": "/tmp/wt",
        },
        profiles=[Profile(name="c", model_provider="t", model_id="cm",
                          system_prompt="s", prompt_template="t"),
                  _validator_profile()],
    )

    prompt = captured["prompt"]
    assert "REPO: example/project" in prompt
    assert "ISSUE: #596" in prompt
    assert "BRANCH UNDER REVIEW: gameplan/596-deadbeef" in prompt
    assert "could not find diff" in prompt
    assert "{{state." not in prompt, f"unrendered placeholder in prompt:\n{prompt}"
    # outcome-gate (#16) maps the hermes-level "verified" to the
    # step-level "success"; the runner's success tuple matches.
    assert result.outcome == "success"
    assert result.profile_name == "v"


def test_rc1_shipped_validator_template_renders_clean():
    """The real example-validator.yaml must not leave literal
    placeholders when rendered with the state the step provides."""
    repo_profile = (
        Path(__file__).parent.parent
        / "profiles" / "example-validator.yaml"
    )
    profile = Profile.from_yaml(repo_profile)
    prompt = profile.render_prompt({
        "repo": "example/project",
        "issue_number": 596,
        "issue": {"title": "T", "body": "B"},
        "branch": "gameplan/596-deadbeef",
        "coder_summary": "summary",
        "previous_failures": [],
    })
    assert "{{state." not in prompt, f"template still has placeholders:\n{prompt}"
    assert "example/project" in prompt
    assert "#596" in prompt
    assert "gameplan/596-deadbeef" in prompt


def test_rc1_shipped_coder_template_renders_clean():
    """The coder template must render cleanly with the state the
    attempt-fix step provides (expected_branch included)."""
    repo_profile = (
        Path(__file__).parent.parent
        / "profiles" / "example-coder.yaml"
    )
    profile = Profile.from_yaml(repo_profile)
    prompt = profile.render_prompt({
        "repo": "example/project",
        "issue_number": 596,
        "expected_branch": "gameplan/596-deadbeef",
        "issue": {"title": "T", "body": "B", "labels": []},
        "branch": None,
        "previous_failure": "",
    })
    assert "{{state." not in prompt, f"template still has placeholders:\n{prompt}"
    assert "gameplan/596-deadbeef" in prompt


# --- Coder/validator must run IN the worktree ---

def test_hermes_subprocess_runs_in_worktree_cwd(monkeypatch, tmp_path):
    """run_hermes_chat must launch hermes with subprocess cwd=<worktree>
    AND TERMINAL_CWD=<worktree>. `--in DIR` alone was empirically
    ignored by the hermes terminal tool (probe: pwd returned the
    launcher's cwd), which let the coder commit into ~/project_repo and
    the validator review the gameplan repo (run a58f92bd)."""
    import subprocess as sp
    from gameplan.profile import Profile
    from gameplan.hermes import run_hermes_chat

    captured = {}

    class FakeCompleted:
        returncode = 0
        stdout = "OUTCOME: fixed\nBRANCH: none\n"
        stderr = "session_id: x"

    def fake_run(cmd, **kwargs):
        captured.update(kwargs)
        return FakeCompleted()

    monkeypatch.setattr(sp, "run", fake_run)
    wt = tmp_path / "wt"
    wt.mkdir()
    profile = Profile(name="p", model_provider="minimax-oauth",
                      model_id="MiniMax-M3", system_prompt="s",
                      prompt_template="t")
    run_hermes_chat(profile, "do a thing", cwd=str(wt), timeout=10)

    assert captured.get("cwd") == str(wt)
    assert captured["env"]["TERMINAL_CWD"] == str(wt)


# --- Explicit OUTCOME line beats prose heuristics ---

def test_explicit_outcome_line_beats_prose_mention():
    """Run d233f072: the coder reasoned 'I cannot honestly claim
    "already-fixed"' and concluded OUTCOME: cannot-fix. The old
    already-fixed prose heuristic ('already-fixed' + 'outcome'
    present) won over the real verdict. The explicit OUTCOME line
    is authoritative."""
    from gameplan.hermes import _parse_output

    answer = (
        'I cannot honestly claim "already-fixed" because AC1 has '
        'never been verified on origin/main.\n\n'
        'OUTCOME: cannot-fix\n'
        'SUMMARY: lever was reverted as a net regression\n'
        'BRANCH: none\n'
    )
    result = _parse_output(stdout=answer, stderr="", duration_s=1.0)
    assert result.outcome == "cannot-fix"


def test_explicit_outcome_last_line_wins():
    from gameplan.hermes import _parse_output

    answer = "OUTCOME: fixed\n\nwait, actually:\nOUTCOME: rejected\n"
    result = _parse_output(stdout=answer, stderr="", duration_s=1.0)
    assert result.outcome == "rejected"


def test_quoted_outcome_mentions_do_not_beat_anchored_verdict():
    """Run a3cb7034 (GUI pilot, 2026-09-08): the validator's review
    QUOTED the coder's `OUTCOME: fixed` claim twice in prose — once
    in the opening paragraph and once in the REASON line AFTER its
    own line-anchored `OUTCOME: rejected`. Last-match-wins over an
    unanchored regex picked the trailing quote and recorded
    outcome='fixed'; the run falsely completed. Only OUTCOME lines
    anchored to line start are verdicts; quoted mid-line mentions
    are discussion."""
    from gameplan.hermes import _parse_output

    answer = (
        "The branch has zero commits ahead of origin/main. The coder's "
        "summary cites `OUTCOME: fixed` but makes no already-on-main claim, "
        "so the empty-branch-no-claim rule governs.\n\n"
        "OUTCOME: rejected\n"
        'REASON: the coder\'s summary, while claiming "OUTCOME: fixed," '
        "cites no SHA, so the outcome is rejected.\n"
    )
    result = _parse_output(stdout=answer, stderr="", duration_s=1.0)
    assert result.outcome == "rejected"


# --- Carry-forward accumulates across steps ---

def test_carry_forward_unions_across_steps(tmp_run_state):
    """Fetch's title/body must still be visible to the step AFTER
    the code step, even though the code step's record doesn't
    carry them. Replacing (instead of unioning) the carry dict
    dropped them (run d233f072: validator saw a blank issue body)."""
    db, worktrees_dir, pl = tmp_run_state

    @step
    class FakeFetch(Step):
        name = "test50_fetch2"

        def run(self, state, profiles):
            return StepResult.success(outcome="fetched",
                                      title="T-596", body="B-596")

    @step
    class FakeCode(Step):
        name = "test50_code2"

        def run(self, state, profiles):
            return StepResult.success(outcome="fixed",
                                      summary="did the work",
                                      branch="b1")

    seen = {}

    @step
    class FakeValidate(Step):
        name = "test50_validate2"

        def run(self, state, profiles):
            seen["title"] = state.get("title")
            seen["body"] = state.get("body")
            seen["summary"] = state.get("summary")
            seen["branch"] = state.get("branch")
            return StepResult.success(outcome="verified")

    run_id = _run_plan(db, worktrees_dir, pl, """\
name: test
steps:
  - id: fetch
    step: test50_fetch2
    profiles: [p]
  - id: code
    step: test50_code2
    profiles: [p]
  - id: validate
    step: test50_validate2
    profiles: [p]
""")

    assert seen["title"] == "T-596"
    assert seen["body"] == "B-596"
    assert seen["summary"] == "did the work"
    assert seen["branch"] == "b1"


# --- cannot-fix halts as needs_human ---

def test_cannot_fix_halts_run_as_needs_human(tmp_run_state):
    """A truthful cannot-fix verdict (blocked ticket) must halt the
    run for a human, not burn retries and end as failed."""
    db, worktrees_dir, pl = tmp_run_state

    attempts = {"n": 0}

    @step
    class BlockedStep(Step):
        name = "test50_blocked"

        def run(self, state, profiles):
            attempts["n"] += 1
            # StepResult.success() hardcodes outcome="success"; the
            # cannot-fix verdict must be set on the field itself
            # (production: AttemptFixResult(outcome="cannot-fix")).
            return StepResult(outcome="cannot-fix",
                              data={"summary": "lever was reverted"})

    run_id = _run_plan(db, worktrees_dir, pl, """\
name: test
steps:
  - id: code
    step: test50_blocked
    profiles: [p]
    max_attempts: 3
    retry_on: [failed]
""")

    record = db.get_run(run_id)
    assert record.status == "needs_human"
    assert attempts["n"] == 1, "cannot-fix must not be retried"


# --- do_validate_fix coder_summary fallback ---

def test_validator_falls_back_to_summary_key(monkeypatch):
    """AttemptFixResult carries the coder's report as 'summary';
    the validator prompt must surface it even when no
    'coder_summary' key exists (run d233f072: validator received
    an empty coder summary)."""
    from gameplan.hermes import HermesResult
    from gameplan.steps.do_validate_fix import DoValidateFixStep

    captured = {}

    def fake_run_hermes_chat(profile, user_prompt, cwd=None, timeout=900):
        captured["prompt"] = user_prompt
        return HermesResult(outcome="verified", summary="ok")

    monkeypatch.setattr("gameplan.hermes.run_hermes_chat", fake_run_hermes_chat)

    step = DoValidateFixStep()
    step.run(
        state={
            "project": "example/project",
            "ticket_id": 596,
            "title": "T", "body": "B",
            "branch": "b1",
            "summary": "the coder said this exact sentence",
            "failures": [],
            "worktree_path": "/tmp/wt",
        },
        profiles=[Profile(name="c", model_provider="t", model_id="cm",
                          system_prompt="s", prompt_template="t"),
                  _validator_profile()],
    )
    assert "the coder said this exact sentence" in captured["prompt"]


def test_pr_url_propagates_to_run_record(tmp_run_state):
    """The pr step's pr_url must land on the runs table. Run 7204f630
    opened a real PR but the run row showed pr_url=NULL because the
    runner never propagated the step result's pr_url field."""
    db, worktrees_dir, pl = tmp_run_state

    @step
    class FakePr(Step):
        name = "test50_fake_pr"

        def run(self, state, profiles):
            return StepResult(outcome="fixed",
                              data={"pr_url": "https://github.com/x/y/pull/1",
                                    "branch": "b1"})

    run_id = _run_plan(db, worktrees_dir, pl, """\
name: test
steps:
  - id: pr
    step: test50_fake_pr
    profiles: [p]
""")

    record = db.get_run(run_id)
    assert record.status == "completed"
    assert record.pr_url == "https://github.com/x/y/pull/1"


def test_runner_skip_lock_bypasses_acquisition(tmp_run_state):
    """The cmd_run flow holds the lock at the CLI layer and passes
    skip_lock=True. The runner must not acquire (or it waits on its
    own process's lock — run 84ccf1d3 deadlocked 30 min on this)."""
    db, worktrees_dir, pl = tmp_run_state

    @step
    class NoopStep(Step):
        name = "test50_skiplock"

        def run(self, state, profiles):
            return StepResult.success(outcome="fixed")

    plans_dir = worktrees_dir.parent / "plans"
    plans_dir.mkdir(exist_ok=True)
    (plans_dir / "test.yaml").write_text("""\
name: test
steps:
  - id: a
    step: test50_skiplock
    profiles: [p]
""")
    plan = Gameplan.from_yaml(plans_dir / "test.yaml")
    runner = Runner(profile_loader=pl, db=db, worktrees_dir=worktrees_dir)

    # Hold the lock as the CLI layer would (same process).
    from gameplan.core.lockfile import Lockfile
    cli_lock = Lockfile(project="example/project", ticket_id=573,
                        locks_dir=worktrees_dir.parent / "locks")
    cli_lock.acquire(run_id="cli-layer", on_lock="fail")
    try:
        with mock.patch("gameplan.runner.Worktree") as mw, \
             mock.patch("gameplan.runner.Lockfile") as ml:
            mw.return_value = mock.MagicMock()
            mw.return_value.branch = "b"
            ml.return_value = mock.MagicMock()
            # Without skip_lock this would raise TimeoutError after
            # max_wait; with skip_lock it runs clean.
            run_id = runner.run(plan, project="example/project",
                                ticket_id=573, project_dir="/tmp",
                                skip_lock=True)
        assert db.get_run(run_id).status == "completed"
    finally:
        cli_lock.release()
