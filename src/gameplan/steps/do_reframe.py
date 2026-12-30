"""DoReframeStep — the old orchestrator's escape valve.

When the validator keeps rejecting a fix, the problem is usually
not the code — it's the approach. The reframe profile reads the
issue, the failure history, and the rejected attempt, and produces
a NEW APPROACH: what was misunderstood, what to do differently.

The guidance lands in state as reframe_guidance; do_attempt_fix
appends it to the coder prompt (same pattern as openspec_context).
Typical wiring: validate --rejected--> reframe --> code-retry (a
second do_attempt_fix step id — DAG steps execute once, so the
retry loop is unrolled in the plan).
"""

from __future__ import annotations

from typing import Any

from gameplan.step import Step, step
from gameplan.steps._helpers.results import ReframeResult


@step
class DoReframeStep(Step):
    name = "do_reframe"

    def run(self, state: dict[str, Any], profiles: list[Any]) -> ReframeResult:
        if not profiles:
            return ReframeResult(
                outcome="needs-human",
                summary="no reframe profile configured",
            )
        profile = profiles[0]

        failures = state.get("failures", []) or []
        failure_lines = "\n".join(
            f"  - {f.get('step', '?')}: {f.get('summary', '?')}"
            for f in failures[-5:]
        ) or "  (none recorded)"
        prompt = (
            "A fix pipeline is stuck. Reframe the problem.\n\n"
            f"ISSUE #{state.get('ticket_id', '?')}: {state.get('title', '')}\n\n"
            f"{state.get('body', '')}\n\n"
            f"WHAT HAS BEEN TRIED (most recent coder summary):\n"
            f"{state.get('summary', '(none)')}\n\n"
            f"FAILURE HISTORY:\n{failure_lines}\n\n"
            "Produce a NEW APPROACH for the next coder attempt:\n"
            "1. What was misunderstood about the issue (be specific)\n"
            "2. Why the tried approach keeps failing\n"
            "3. The concrete different approach to take — files, "
            "interfaces, order of work\n\n"
            "Be direct and specific. This text goes verbatim into the "
            "next coder's prompt."
        )

        from gameplan.hermes import run_hermes_chat

        worktree = state.get("worktree_path")
        from pathlib import Path

        result = run_hermes_chat(
            profile=profile,
            user_prompt=prompt,
            cwd=Path(str(worktree)) if worktree else None,
            timeout=int(state.get("step_timeout", 900)),
        )
        guidance = (result.summary or result.raw_output or "").strip()
        if not guidance:
            return ReframeResult(
                outcome="needs-human",
                summary="reframe produced no guidance",
                cost_usd=result.cost_usd,
            )
        return ReframeResult(
            outcome="reframed",
            summary=guidance[:500],
            reframe_guidance=guidance,
            cost_usd=result.cost_usd,
            profile_name=getattr(profile, "name", ""),
        )
