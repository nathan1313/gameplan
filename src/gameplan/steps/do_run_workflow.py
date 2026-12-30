"""DoRunWorkflowStep — trigger + poll a GitHub Actions workflow.

Until now do_run_tests only ran shell commands locally. Many
flows delegate heavy work to GitHub Actions (E2E suites,
security scans, cross-platform builds, signed releases) and
need to wait on them. Today: do_attempt_fix pushes branch →
manual `gh workflow run e2e.yml` → manual `gh run list` →
manual verify → do_merge_pr. Four manual steps for what should
be one plan step.

State keys read:
    state.run_workflow_project          str (e.g. "owner/repo")
    state.run_workflow_name             str (workflow file or display name)
    state.run_workflow_ref              str (default: current branch)
    state.run_workflow_inputs           dict (workflow_dispatch inputs)
    state.run_workflow_wait             bool (default True; if False, fire-and-forget)
    state.run_workflow_timeout_seconds  int (default 3600)
    state.run_workflow_poll_interval    int (default 30)

State keys written (via StepResult.data):
    workflow_run_id, workflow_run_url, workflow_conclusion,
    workflow_logs_path (if logs downloaded), workflow_elapsed_seconds

Outcomes:
    success         conclusion is "success"
    failure         conclusion is "failure" or "timed_out"
    infra_failure   workflow run timeout
    needs_human     conclusion is "cancelled" or "action_required"
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from typing import Any

from gameplan.github import gh_auth_token
from gameplan.step import Step, StepResult, step


_DEFAULT_TIMEOUT = 3600
_DEFAULT_POLL = 30


def _run_gh(cmd: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env={"GH_TOKEN": gh_auth_token(), "PATH": os.environ.get("PATH", "")},
    )
    return proc.returncode, proc.stdout, proc.stderr


def _validate_state(state: dict) -> StepResult | None:
    project = state.get("run_workflow_project")
    if not project or "/" not in project:
        return StepResult.failure(
            error=f"run_workflow_project must be 'owner/repo', got {project!r}"
        )

    name = state.get("run_workflow_name")
    if not name or not isinstance(name, str):
        return StepResult.failure(
            error=f"run_workflow_name is required, got {name!r}"
        )

    ref = state.get("run_workflow_ref")
    if ref is not None and not isinstance(ref, str):
        return StepResult.failure(
            error=f"run_workflow_ref must be str, got {ref!r}"
        )

    inputs = state.get("run_workflow_inputs")
    if inputs is not None and not isinstance(inputs, dict):
        return StepResult.failure(
            error=f"run_workflow_inputs must be dict, got {type(inputs).__name__}"
        )

    wait = state.get("run_workflow_wait", True)
    if not isinstance(wait, bool):
        return StepResult.failure(
            error=f"run_workflow_wait must be bool, got {type(wait).__name__}"
        )

    try:
        int(state.get("run_workflow_timeout_seconds", _DEFAULT_TIMEOUT))
        int(state.get("run_workflow_poll_interval", _DEFAULT_POLL))
    except (TypeError, ValueError):
        return StepResult.failure(error="run_workflow_timeout_seconds and run_workflow_poll_interval must be int")

    return None


def _trigger(project: str, name: str, ref: str, inputs: dict | None) -> tuple[bool, str]:
    cmd = ["gh", "workflow", "run", name, "--repo", project, "--ref", ref]
    if inputs:
        for k, v in inputs.items():
            cmd.extend(["-f", f"{k}={v}"])
    rc, out, err = _run_gh(cmd)
    if rc != 0:
        return False, err.strip() or out.strip() or f"gh workflow run returned {rc}"
    return True, out


def _latest_run_for_workflow(project: str, name: str) -> dict | None:
    """Get the most recent run for a workflow file (or display name).

    Polls briefly to handle the case where gh hasn't registered the run yet.
    """
    # Try gh run list with --workflow
    for _ in range(5):
        cmd = [
            "gh", "run", "list",
            "--repo", project,
            "--workflow", name,
            "--limit", "1",
            "--json", "databaseId,name,status,conclusion,createdAt,updatedAt,url,headBranch,headSha,displayTitle",
        ]
        rc, out, err = _run_gh(cmd)
        if rc == 0:
            try:
                results = json.loads(out.strip() or "[]")
                if results:
                    return results[0]
            except json.JSONDecodeError:
                pass
        time.sleep(2)

    # Fallback: gh api
    cmd = [
        "gh", "api",
        f"repos/{project}/actions/runs?per_page=1",
        "--jq", ".workflow_runs[0]",
    ]
    rc, out, err = _run_gh(cmd)
    if rc == 0 and out.strip():
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            return None
    return None


def _poll_run(project: str, run_id: str | int, timeout_seconds: int, poll_interval: int) -> dict:
    """Poll a run until it reaches a terminal state or times out.

    Returns dict with keys: status, conclusion, timed_out (bool).
    """
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        cmd = [
            "gh", "run", "view", str(run_id),
            "--repo", project,
            "--json", "status,conclusion,url,displayTitle",
        ]
        rc, out, err = _run_gh(cmd)
        if rc == 0:
            try:
                data = json.loads(out.strip())
                status = data.get("status", "")
                conclusion = data.get("conclusion")
                if status == "completed":
                    return {
                        "status": status,
                        "conclusion": conclusion,
                        "url": data.get("url"),
                        "display_title": data.get("displayTitle"),
                        "timed_out": False,
                    }
            except json.JSONDecodeError:
                pass
        time.sleep(poll_interval)
    return {"status": "in_progress", "conclusion": None, "timed_out": True}


@step
class DoRunWorkflowStep(Step):
    name = "do_run_workflow"

    def run(self, state: dict, profiles: list) -> StepResult:
        bad = _validate_state(state)
        if bad is not None:
            return bad

        project = state["run_workflow_project"]
        name = state["run_workflow_name"]
        ref = state.get("run_workflow_ref") or "main"
        inputs = state.get("run_workflow_inputs")
        wait = state.get("run_workflow_wait", True)
        timeout = int(state.get("run_workflow_timeout_seconds", _DEFAULT_TIMEOUT))
        poll_interval = int(state.get("run_workflow_poll_interval", _DEFAULT_POLL))

        # Trigger
        ok, msg = _trigger(project, name, ref, inputs)
        if not ok:
            return StepResult.failure(
                error=f"gh workflow run failed: {msg}",
                project=project,
                workflow=name,
            )

        # Find the run we just created
        run = _latest_run_for_workflow(project, name)
        if run is None:
            return StepResult.failure(
                error="could not locate the triggered workflow run",
                project=project,
                workflow=name,
            )

        run_id = run.get("databaseId") or run.get("id")
        run_url = run.get("url") or run.get("html_url")

        if not wait:
            return StepResult.success(
                workflow_run_id=run_id,
                workflow_run_url=run_url,
                workflow_name=name,
                project=project,
                status="triggered",
            )

        # Poll to completion
        started_at = time.monotonic()
        result = _poll_run(project, run_id, timeout, poll_interval)
        elapsed = time.monotonic() - started_at

        if result["timed_out"]:
            return StepResult(
                outcome="infra_failure",
                data={
                    "error": f"workflow {name} did not complete within {timeout}s",
                    "workflow_run_id": run_id,
                    "workflow_run_url": run_url,
                    "workflow_name": name,
                    "project": project,
                    "workflow_elapsed_seconds": elapsed,
                },
            )

        conclusion = result["conclusion"]
        # Map gh's conclusion values to our outcome vocabulary
        if conclusion == "success":
            outcome = "success"
        elif conclusion == "failure":
            outcome = "failure"
        elif conclusion in ("cancelled", "action_required"):
            outcome = "needs_human"
        elif conclusion == "timed_out":
            outcome = "infra_failure"
        else:  # None, "skipped", or unexpected
            outcome = "failure"

        step_result = StepResult(
            outcome=outcome,
            data={
                "workflow_run_id": run_id,
                "workflow_run_url": run_url,
                "workflow_conclusion": conclusion,
                "workflow_name": name,
                "workflow_display_title": result.get("display_title"),
                "project": project,
                "workflow_elapsed_seconds": elapsed,
            },
        )

        if outcome == "failure":
            step_result.data["error"] = f"workflow {name} failed (conclusion={conclusion})"
        elif outcome == "needs_human":
            step_result.data["reason"] = conclusion

        return step_result
