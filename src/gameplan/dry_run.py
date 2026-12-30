"""Dry-run mode: render a plan's prompts and per-step budgets without invoking hermes.

Issue #101 — `gameplan run --dry-run <plan> --project owner/repo --ticket N` lets an
operator iterate on a workflow in seconds. The CLI surfaces what the model would
see (the system prompt, the rendered user prompt, the budget cap) plus any errors
that would surface on a real run (missing profile, nested hive, all workers
unavailable).

The same code is intended to back a future "Preview" button in the Tauri GUI:
`dry_run_plan` returns a structured dict; the GUI renders it as a modal.

Implementation notes:
- No hermes subprocess is spawned — pure rendering over the loaded plan/profile.
- State values are placeholders (empty strings, marked as such). The operator
  sees which fields each step consumes so they know the upstream contract.
- Hive profiles are rendered as the manager protocol block + worker roster with
  per-worker budget caps + a sample first-turn user prompt. No manager call is
  simulated (we don't have a model to call); the protocol block is what the
  operator should review.
- Errors are accumulated per-step, not raised, so a single missing profile
  doesn't block the operator from seeing the rest of the plan.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from gameplan.plan import Gameplan
from gameplan.profile import Profile, HiveConfig, HiveWorker
from gameplan.profile_loader import ProfileLoader, ProfileNotFound, InvalidProfile
from gameplan import steps as _steps  # noqa: F401  -- registers all built-in steps
from gameplan.step import all_step_names, get_step_class


# Sentinel marker for placeholder values in rendered prompts. Lets the operator
# tell apart "this field is empty because we haven't fetched the issue yet"
# from "this prompt genuinely has an empty value here".
PLACEHOLDER = "<empty — populated at runtime by upstream step>"


# Secret keys that the dry-run redactor scans for. These are common credential
# names; the regex looks for the pattern `KEY=VALUE` or `"KEY": "VALUE"`.
# Anything matched is replaced with `KEY=[REDACTED]` so a dry-run on a profile
# that contains e.g. `{{env.MY_API_KEY}}` doesn't leak into shell history.
_SECRET_KEY_PATTERNS = (
    "API_KEY", "SECRET", "TOKEN", "PASSWORD", "PASSWD",
    "PRIVATE_KEY", "CLIENT_SECRET", "ACCESS_KEY",
)


def _redact_secrets(text: str) -> str:
    """Best-effort secret redaction in rendered prompt text.

    The patterns below are intentionally conservative — false positives (e.g.
    a system prompt that says "the API_KEY env var is set in CI") get
    redacted. The operator sees a redacted prompt in dry-run but the real run
    is unaffected because redaction only happens here, never on the wire to
    hermes.
    """
    import re
    if not text:
        return text
    redacted = text
    for key in _SECRET_KEY_PATTERNS:
        redacted = re.sub(
            rf'({re.escape(key)}\s*[:=]\s*)(["\']?)([^\s,"\']{{4,}})\2',
            rf'\1\2[REDACTED]\2',
            redacted,
            flags=re.IGNORECASE,
        )
    return redacted


@dataclass
class StepPreview:
    """Rendered preview of one step in the plan.

    The shape is the contract both CLI and GUI consume:
    - `step_id` / `step_name` / `index`: identifying fields
    - `profiles`: list of profile names the step uses (one for normal, N for MoA)
    - `system_prompt` / `user_prompt`: what would be sent to hermes
    - `budget_usd`: cap from the profile (None = uncapped)
    - `hive`: populated when the resolved profile is a hive; otherwise None
    - `errors`: list of strings (profile missing, nested hive, etc.) — present
      when this step would fail at runtime
    """
    step_id: str
    step_name: str
    index: int
    profiles: list[str] = field(default_factory=list)
    system_prompt: str = ""
    user_prompt: str = ""
    budget_usd: Optional[float] = None
    hive: Optional[dict[str, Any]] = None
    errors: list[str] = field(default_factory=list)
    deferred: bool = False
    max_attempts: int = 1


@dataclass
class DryRunResult:
    """Sum of all step previews + plan-level errors.

    This is the return value of `Runner.dry_run` and the top-level JSON
    document emitted by `--dry-run --json`.
    """
    plan: str
    project: str
    ticket_id: int
    steps: list[StepPreview] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    total_budget_cap_usd: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly shape."""
        return {
            "plan": self.plan,
            "project": self.project,
            "ticket_id": self.ticket_id,
            "total_budget_cap_usd": self.total_budget_cap_usd,
            "errors": list(self.errors),
            "steps": [
                {
                    "index": s.index,
                    "step_id": s.step_id,
                    "step_name": s.step_name,
                    "profiles": list(s.profiles),
                    "budget_usd": s.budget_usd,
                    "system_prompt": s.system_prompt,
                    "user_prompt": s.user_prompt,
                    "hive": s.hive,
                    "errors": list(s.errors),
                    "deferred": s.deferred,
                    "max_attempts": s.max_attempts,
                }
                for s in self.steps
            ],
        }


# Manager protocol — kept in sync with `hermes._MANAGER_PROTOCOL` so the
# operator sees the actual block the manager profile receives. If you change
# the protocol there, change it here.
_MANAGER_PROTOCOL_TEMPLATE = """

---

You are the MANAGER of this hive. Your workers:
{roster}

Every turn you MUST either delegate or finalize:

  DELEGATE: <worker-name>
  TASK: <what you want that worker to do, referencing their prior output>

  FINAL: <the complete final answer honoring the output contract above>

Rules:
- NOTHING runs unless you delegate it. Workers cost money: delegate only to workers the task actually needs. You may finalize without delegating at all.
- You may emit multiple DELEGATE blocks in one turn; they run in parallel.
- Workers keep their own sessions: feedback like "address point 2 from your last attempt" works.
- After each DELEGATE turn you will see the workers' new outputs labeled by role.
- When the work satisfies the task, emit FINAL: and nothing else. The FINAL answer must honor the output contract exactly (including any required OUTCOME:/BRANCH: lines).
- End your FINAL answer with a verdict line: VERDICT: VERIFIED (the work holds up) or VERDICT: REJECTED (the work does not satisfy the task — say why in the body).
- If you produce no directives, your whole output is treated as the FINAL answer."""


def _hive_roster(workers: list[HiveWorker]) -> str:
    """Format the hive worker roster block shown to the manager."""
    lines = []
    for w in workers:
        role = (w.role or w.profile).strip()
        lines.append(f"- {w.profile}  (role: {role})")
    return "\n".join(lines) if lines else "  (no workers configured)"


def _build_hive_preview(profile: Profile, user_prompt: str) -> dict[str, Any]:
    """Render a hive profile's preview: manager protocol + worker info."""
    hive = profile.hive
    if hive is None:
        return {}
    worker_previews = []
    roster_lines = []
    for w in hive.workers:
        worker_previews.append({
            "name": w.profile,
            "role": (w.role or w.profile),
            "prompt_template_preview": "",
            "budget_usd": None,
            "errors": [],
        })
        roster_lines.append(f"- {w.profile}  (role: {(w.role or w.profile).strip()})")
    protocol_block = _MANAGER_PROTOCOL_TEMPLATE.format(
        roster="\n".join(roster_lines) if roster_lines else "  (no workers configured)"
    )
    return {
        "manager_profile": profile.name,
        "manager_system_prompt": profile.system_prompt or "",
        "manager_user_prompt_first_turn": user_prompt,
        "manager_protocol_block": protocol_block,
        "max_rounds": hive.max_rounds,
        "workers": worker_previews,
    }


def _preview_profile_prompts(
    profile: Profile,
    state: dict[str, Any],
) -> tuple[str, str]:
    """Return (system_prompt, user_prompt) for one profile invocation."""
    return (
        profile.system_prompt or "",
        profile.render_prompt(state),
    )


# Truncation length for system_prompt and user_prompt in text output. JSON
# output keeps the full text; this only affects the CLI's pretty output.
_PREVIEW_TEXT_LIMIT = 2000


def _truncate(text: str, limit: int = _PREVIEW_TEXT_LIMIT) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... ({len(text) - limit} more chars)"


def dry_run_plan(
    plan: Gameplan,
    project: str,
    ticket_id: int,
    profile_loader: ProfileLoader,
    project_dir: Optional[Path] = None,
) -> DryRunResult:
    """Render previews for every step in `plan` without invoking hermes.

    No subprocess is spawned; no DB rows are written; no worktree is created;
    no lock is acquired. The operator sees what each step would send to the
    model and how much each step would cost (worst-case = full profile
    budget).

    Errors per step are accumulated rather than raised, so a single bad
    profile doesn't block the operator from seeing the rest of the plan.
    Plan-level errors (e.g. unknown step in registry) go on `result.errors`.
    """
    result = DryRunResult(
        plan=plan.name,
        project=project,
        ticket_id=ticket_id,
    )

    registered_steps = set(all_step_names())
    registered_profiles = set(profile_loader.list_names())

    # Synthetic state: empty values for fields that an upstream step would
    # normally populate. Empty strings (not PLACEHOLDER) in the render so
    # `render_prompt`'s lookup returns "" and the template prints nothing;
    # we put PLACEHOLDER in the comment-style annotations only.
    base_state: dict[str, Any] = {
        "worktree_path": str(project_dir) if project_dir else PLACEHOLDER,
        "project": project,
        "ticket_id": ticket_id,
        "title": PLACEHOLDER,
        "body": PLACEHOLDER,
        "labels": [],
        "branch": PLACEHOLDER,
        "expected_branch": PLACEHOLDER,
        "previous_failure_summary": "",
        "failures": [],
        "issue": {
            "title": PLACEHOLDER,
            "body": PLACEHOLDER,
            "labels": [],
        },
        "repo": project,
        "issue_number": ticket_id,
    }

    try:
        step_order = plan.topological_order()
    except Exception as e:
        result.errors.append(f"plan order: {e}")
        return result

    for index, step_def in enumerate(step_order):
        preview = StepPreview(
            step_id=step_def.id,
            step_name=step_def.step,
            index=index,
            max_attempts=step_def.max_attempts,
            deferred=bool(getattr(step_def, "defer", False)),
        )

        if step_def.step not in registered_steps:
            preview.errors.append(
                f"step {step_def.step!r} not registered. "
                f"Run `gameplan step list` for the available steps."
            )
            result.steps.append(preview)
            continue

        profiles: list[Profile] = []
        for name in step_def.profiles:
            try:
                profiles.append(profile_loader.load(name))
            except (ProfileNotFound, InvalidProfile) as e:
                preview.errors.append(f"profile {name!r}: {e}")
            except Exception as e:
                preview.errors.append(f"profile {name!r}: unexpected error: {e}")

        if profiles:
            preview.profiles = [p.name for p in profiles]
            first = profiles[0]
            preview.budget_usd = first.budget_usd
            preview.system_prompt, preview.user_prompt = _preview_profile_prompts(
                first, base_state,
            )
            preview.system_prompt = _redact_secrets(preview.system_prompt)
            preview.user_prompt = _redact_secrets(preview.user_prompt)
            hive_profile = next((p for p in profiles if p.hive), None)
            if hive_profile is not None:
                preview.hive = _build_hive_preview(hive_profile, preview.user_prompt)
                for wp in preview.hive["workers"]:
                    try:
                        worker = profile_loader.load(wp["name"])
                    except Exception as e:
                        wp["errors"].append(f"load failed: {e}")
                        continue
                    if getattr(worker, "hive", None):
                        wp["errors"].append(
                            "nested hive — hives cannot contain hives"
                        )
                        continue
                    wp["budget_usd"] = worker.budget_usd
                    ws, wu = _preview_profile_prompts(worker, base_state)
                    wp["system_prompt"] = _redact_secrets(ws)
                    wp["user_prompt"] = _redact_secrets(wu)
                    wp["prompt_template_preview"] = _truncate(wu)
                preview.budget_usd = 0.0
            else:
                moa_total = sum(p.budget_usd or 0.0 for p in profiles)
                if len(profiles) > 1 and moa_total > (preview.budget_usd or 0.0):
                    preview.budget_usd = moa_total

        result.steps.append(preview)
        if preview.budget_usd:
            result.total_budget_cap_usd += preview.budget_usd

    return result


# -----------------------------------------------------------------
# Pretty-printing (CLI text output)
# -----------------------------------------------------------------

def format_dry_run_text(result: DryRunResult) -> str:
    """Render `DryRunResult` for the operator's terminal.

    Layout: a header with run-identity, then per-step sections prefixed
    with `## STEP <id>` (greppable), then a footer with the total cost
    ceiling and any plan-level errors.

    Color is intentionally avoided — terminals in CI / SSH may not honor
    ANSI, and operators piping to `less` or `tee` shouldn't have to
    worry about it. Section headers are line-bounded for grep.
    """
    lines: list[str] = []
    lines.append(f"DRY RUN — plan={result.plan} project={result.project} ticket=#{result.ticket_id}")
    lines.append(f"steps: {len(result.steps)} (no hermes call, no DB write, no worktree)")
    lines.append("")

    if result.errors:
        lines.append("PLAN ERRORS:")
        for err in result.errors:
            lines.append(f"  ! {err}")
        lines.append("")

    for s in result.steps:
        lines.append(f"## STEP {s.step_id}  ({s.index + 1}/{len(result.steps)})  step_name={s.step_name}")
        meta = []
        if s.profiles:
            meta.append(f"profiles={','.join(s.profiles)}")
        if s.budget_usd is not None:
            meta.append(f"budget_cap=${s.budget_usd:.4f}")
        meta.append(f"max_attempts={s.max_attempts}")
        if s.deferred:
            meta.append("deferred")
        if meta:
            lines.append(f"  meta: {' | '.join(meta)}")
        if s.errors:
            lines.append("  errors:")
            for err in s.errors:
                lines.append(f"    ! {err}")
        if s.system_prompt:
            lines.append("  system_prompt (truncated to 2000 chars):")
            for line in _truncate(s.system_prompt).splitlines() or [""]:
                lines.append(f"    | {line}")
            lines.append("")
        if s.user_prompt:
            lines.append(f"  user_prompt (truncated to {_PREVIEW_TEXT_LIMIT} chars):")
            for line in _truncate(s.user_prompt).splitlines() or [""]:
                lines.append(f"    > {line}")
            lines.append("")
        if s.hive is not None:
            h = s.hive
            lines.append(f"  HIVE manager={h['manager_profile']} max_rounds={h['max_rounds']}")
            if h.get("manager_system_prompt"):
                lines.append("  manager system_prompt:")
                for line in h["manager_system_prompt"].splitlines() or [""]:
                    lines.append(f"    | {line}")
                lines.append("")
            if h.get("manager_user_prompt_first_turn"):
                lines.append("  manager first-turn user_prompt (what the manager sees):")
                for line in _truncate(h["manager_user_prompt_first_turn"]).splitlines() or [""]:
                    lines.append(f"    > {line}")
                lines.append("")
            lines.append("  workers:")
            for w in h["workers"]:
                wlines = [f"    - {w['name']}  (role: {w['role']})"]
                if w.get("budget_usd") is not None:
                    wlines.append(f"      budget_cap=${w['budget_usd']:.4f}")
                if w.get("errors"):
                    for err in w["errors"]:
                        wlines.append(f"      ! {err}")
                if w.get("prompt_template_preview"):
                    wlines.append("      prompt_template:")
                    for line in w["prompt_template_preview"].splitlines() or [""]:
                        wlines.append(f"        > {line}")
                lines.extend(wlines)
            lines.append("")

    lines.append("---")
    lines.append(f"total budget cap (worst-case, sum of per-step caps): ${result.total_budget_cap_usd:.4f}")
    lines.append("no hermes call was made. to run for real: omit --dry-run.")
    return "\n".join(lines)
