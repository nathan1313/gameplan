"""DoPollInboxStep — find new issues matching filters, with delta tracking.

Until now plans sat idle until the operator ran `gameplan run
--ticket <id>`. The auto-triage flow needs to discover work on
its own. do_poll_inbox queries GitHub for issues matching a
filter, returns the delta (issues not seen in previous polls),
and persists the last-seen IDs to a state file.

This closes the auto-triage inbox loop:
  poll → dispatch_batch → poll → ...

State keys read:
    state.poll_inbox_project              str (e.g. "owner/repo")
    state.poll_inbox_label_include        list[str], optional
    state.poll_inbox_label_exclude        list[str], optional
    state.poll_inbox_state                str (default "open")
    state.poll_inbox_since                str (ISO8601), optional
    state.poll_inbox_limit                int (default 50)
    state.poll_inbox_state_file           str, optional override
    state.poll_inbox_lookback_days        int (default 30, if no state file)

State keys written (via StepResult.data):
    poll_inbox_new_issues   list[{number, title, labels, state, createdAt, url}]
    poll_inbox_seen_count   int
    poll_inbox_state_file   str (absolute path)

Outcomes:
    success         new issues found and tracked
    failure         invalid state, gh failure, or unreadable state file
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from gameplan.github import gh_auth_token
from gameplan.step import Step, StepResult, step


_DEFAULT_LIMIT = 50
_DEFAULT_LOOKBACK_DAYS = 30
_DEFAULT_STATE_DIR = "~/.gameplan/inbox_state"


def _run_gh(cmd: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env={"GH_TOKEN": gh_auth_token(), "PATH": os.environ.get("PATH", "")},
    )
    return proc.returncode, proc.stdout, proc.stderr


def _default_state_file(project: str) -> Path:
    safe = project.replace("/", "__")
    return Path(os.path.expanduser(_DEFAULT_STATE_DIR)) / f"{safe}.json"


def _read_state(path: Path) -> tuple[set[int], str | None]:
    """Return (seen_issue_ids, last_polled_at_iso)."""
    if not path.exists():
        return set(), None
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        # Corrupt state file — treat as fresh start so we don't
        # silently swallow all new issues
        return set(), None
    ids = {int(x) for x in data.get("seen_ids", []) if str(x).isdigit()}
    return ids, data.get("last_polled_at")


def _write_state(path: Path, seen_ids: set[int], seen_issues: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "seen_ids": sorted(seen_ids),
        "last_polled_at": datetime.now(timezone.utc).isoformat(),
        "last_seen_issues": seen_issues[:50],  # cap for size
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2))
    tmp.rename(path)  # atomic on POSIX


def _validate_state(state: dict) -> StepResult | None:
    project = state.get("poll_inbox_project")
    if not project or "/" not in project:
        return StepResult.failure(
            error=f"poll_inbox_project must be 'owner/repo', got {project!r}"
        )

    for key in ("poll_inbox_label_include", "poll_inbox_label_exclude"):
        v = state.get(key)
        if v is not None and not isinstance(v, list):
            return StepResult.failure(
                error=f"{key} must be list[str], got {type(v).__name__}"
            )
        if v is not None:
            for label in v:
                if not isinstance(label, str):
                    return StepResult.failure(
                        error=f"{key} entries must be str, got {type(label).__name__}"
                    )

    label_include = state.get("poll_inbox_label_include") or []
    label_exclude = state.get("poll_inbox_label_exclude") or []
    if set(label_include) & set(label_exclude):
        return StepResult.failure(
            error="poll_inbox_label_include and poll_inbox_label_exclude must be disjoint"
        )

    if state.get("poll_inbox_state") and state["poll_inbox_state"] not in ("open", "closed", "all"):
        return StepResult.failure(
            error=f"poll_inbox_state must be 'open'|'closed'|'all', got {state['poll_inbox_state']!r}"
        )

    try:
        int(state.get("poll_inbox_limit", _DEFAULT_LIMIT))
    except (TypeError, ValueError):
        return StepResult.failure(
            error=f"poll_inbox_limit must be int, got {state.get('poll_inbox_limit')!r}"
        )

    return None


def _build_cmd(project: str, state: dict) -> list[str]:
    cmd = [
        "gh", "issue", "list",
        "--repo", project,
        "--limit", str(int(state.get("poll_inbox_limit", _DEFAULT_LIMIT))),
        "--json", "number,title,labels,state,createdAt,updatedAt,author,url",
        "--state", state.get("poll_inbox_state", "open"),
    ]
    for label in state.get("poll_inbox_label_include") or []:
        cmd.extend(["--label", label])
    for label in state.get("poll_inbox_label_exclude") or []:
        cmd.extend(["--search", f"-label:{label}"])
    if state.get("poll_inbox_since"):
        cmd.extend(["--search", f"created:>{state['poll_inbox_since']}"])
    return cmd


@step
class DoPollInboxStep(Step):
    name = "do_poll_inbox"

    def run(self, state: dict, profiles: list) -> StepResult:
        bad = _validate_state(state)
        if bad is not None:
            return bad

        project = state["poll_inbox_project"]
        state_file = (
            Path(state["poll_inbox_state_file"])
            if state.get("poll_inbox_state_file")
            else _default_state_file(project)
        )

        # Read prior delta
        seen_ids, last_polled_at = _read_state(state_file)

        # If no state file and no since filter, default to N-day lookback
        cmd = _build_cmd(project, state)
        if last_polled_at is None and not state.get("poll_inbox_since"):
            lookback_days = int(state.get("poll_inbox_lookback_days", _DEFAULT_LOOKBACK_DAYS))
            cutoff = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).date().isoformat()
            # Replace any --search args with our cutoff window
            cmd = [c for i, c in enumerate(cmd) if not (c == "--search" or (i > 0 and cmd[i - 1] == "--search" and "created:>" in c))]
            cmd.extend(["--search", f"created:>{cutoff}"])

        rc, out, err = _run_gh(cmd)
        if rc != 0:
            return StepResult.failure(
                error=err.strip() or out.strip() or f"gh returned {rc}",
                gh_cmd=cmd,
                state_file=str(state_file),
            )

        try:
            issues = json.loads(out.strip() or "[]")
        except json.JSONDecodeError as e:
            return StepResult.failure(
                error=f"gh output not valid JSON: {e}",
                raw_output=out[:500],
            )

        if not isinstance(issues, list):
            return StepResult.failure(
                error=f"gh output not a list, got {type(issues).__name__}",
            )

        # Apply exclude filter (gh's --search -label: doesn't always work
        # reliably across gh versions — do it client-side as well)
        excludes = set(state.get("poll_inbox_label_exclude") or [])
        if excludes:
            issues = [
                issue for issue in issues
                if not any(
                    isinstance(label, dict) and label.get("name") in excludes
                    for label in issue.get("labels", [])
                )
            ]

        # Compute delta
        new_issues = [issue for issue in issues if int(issue.get("number", -1)) not in seen_ids]

        # Update state file
        all_seen = seen_ids | {int(issue["number"]) for issue in issues if "number" in issue}
        try:
            _write_state(state_file, all_seen, issues)
        except OSError as e:
            return StepResult.failure(
                error=f"could not write state file: {e}",
                state_file=str(state_file),
            )

        return StepResult.success(
            poll_inbox_new_issues=new_issues,
            poll_inbox_seen_count=len(seen_ids),
            poll_inbox_total_count=len(issues),
            poll_inbox_state_file=str(state_file),
            project=project,
            new_issue_numbers=[int(i["number"]) for i in new_issues],
        )
