"""DoMergePrStep — merge the PR opened by do_create_pr.

Flow:
1. Read pr_url from state (parse the PR number out of it).
2. gh pr view: deterministic gates first — not OPEN, CONFLICTING,
   or failing required checks → needs-human (no model spent).
3. Model gate: the merge profile (cheap — minimax M2.1) gets the
   PR title, check rollup, and validation summary, and answers
   MERGE or HOLD: <reason>. HOLD → needs-human with the reason.
4. MERGE → mark the draft ready (do_create_pr opens drafts), then
   gh pr merge --squash --delete-branch --auto, with the ported
   enablePullRequestAutoMerge fallback to a plain synchronous merge.

The merge mechanics live in gh_ops.merge_pr (ported from
crewai-pipeline); the model's only job is the judgment call.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from gameplan.step import Step, step
from gameplan.steps._helpers.results import MergePrResult

_PR_NUMBER_RE = re.compile(r"/pull/(\d+)")

# Merge-gate protocol: the model's answer starts with one of these.
_MERGE_TOKEN = "MERGE"
_HOLD_TOKEN = "HOLD"


def _checks_failing(rollup: list[dict[str, Any]]) -> list[str]:
    """Names of completed-but-failed checks. Pending checks are NOT
    failures — --auto waits for them."""
    out = []
    for c in rollup:
        status = (c.get("status") or "").upper()
        conclusion = (c.get("conclusion") or "").upper()
        if status == "COMPLETED" and conclusion in ("FAILURE", "TIMED_OUT", "CANCELLED"):
            out.append(c.get("name") or c.get("context") or "unknown")
    return out


@step
class DoMergePrStep(Step):
    name = "do_merge_pr"

    def run(self, state: dict[str, Any], profiles: list[Any]) -> MergePrResult:
        pr_url = state.get("pr_url", "") or ""
        repo = state.get("project", "")
        m = _PR_NUMBER_RE.search(pr_url)
        if not m:
            # "no-op" is success-vocabulary: on the on-main
            # discovery path there is legitimately nothing to merge
            # and the run should complete, not fail. ("skipped" is
            # failure-routed for create_pr's empty-diff case.)
            return MergePrResult(
                outcome="no-op",
                summary="no pr_url in state (nothing to merge)",
            )
        if not repo:
            return MergePrResult(outcome="failed", summary="no project in state", pr_url=pr_url)
        number = int(m.group(1))

        from gameplan.gh_ops import mark_pr_ready, merge_pr, pr_view

        view = pr_view(repo, number)
        if not view:
            return MergePrResult(
                outcome="failed",
                summary=f"gh pr view {number} failed",
                pr_url=pr_url,
            )

        # --- Deterministic gates (no model spent) ---
        pr_state = (view.get("state") or "").upper()
        if pr_state != "OPEN":
            return MergePrResult(
                outcome="needs-human",
                summary=f"PR #{number} is {pr_state}, not OPEN",
                pr_url=pr_url,
            )
        if (view.get("mergeable") or "").upper() == "CONFLICTING":
            # Routable: plans can edge merge --conflicting-->
            # do_resolve_conflicts --> merge-retry. Without the edge
            # this halts to needs-human exactly as before.
            return MergePrResult(
                outcome="conflicting",
                summary=f"PR #{number} has merge conflicts",
                pr_url=pr_url,
            )
        failing = _checks_failing(view.get("statusCheckRollup") or [])
        if failing:
            return MergePrResult(
                outcome="needs-human",
                summary=f"PR #{number} has failing checks: {', '.join(failing)}",
                pr_url=pr_url,
            )

        # --- Model gate ---
        if profiles:
            verdict, reason, cost = self._model_gate(
                profiles[0], state, view, number,
            )
        else:
            # No profile configured → deterministic-only merge.
            verdict, reason, cost = _MERGE_TOKEN, "no merge profile; gates passed", 0.0
        if verdict != _MERGE_TOKEN:
            return MergePrResult(
                outcome="needs-human",
                summary=f"merge held: {reason}",
                pr_url=pr_url,
                cost_usd=cost,
            )

        # --- Merge ---
        if view.get("isDraft") and not mark_pr_ready(repo, number):
            return MergePrResult(
                outcome="failed",
                summary=f"could not mark draft PR #{number} ready",
                pr_url=pr_url,
                cost_usd=cost,
            )
        ok, detail = merge_pr(repo, number)
        if ok:
            return MergePrResult(
                outcome="merged",
                summary=f"PR #{number} merged (squash, auto)",
                pr_url=pr_url,
                method="squash",
                cost_usd=cost,
            )
        return MergePrResult(
            outcome="failed",
            summary=f"gh pr merge failed: {detail}",
            pr_url=pr_url,
            cost_usd=cost,
        )

    def _model_gate(
        self, profile: Any, state: dict[str, Any], view: dict[str, Any], number: int,
    ) -> tuple[str, str, float]:
        """Ask the merge profile for a MERGE/HOLD verdict.

        Parse miss defaults to HOLD — an unmerged PR is recoverable,
        a bad merge is not.
        """
        from gameplan.hermes import run_hermes_chat

        worktree = state.get("worktree_path")
        checks = view.get("statusCheckRollup") or []
        check_lines = "\n".join(
            f"  - {c.get('name', '?')}: {c.get('status', '?')}/{c.get('conclusion', '')}"
            for c in checks
        ) or "  (none)"
        prompt = (
            f"You are the merge decider for PR #{number}: {view.get('title', '')}\n"
            f"URL: {view.get('url', '')}\n"
            f"Issue validation summary: {state.get('summary', '(none)')}\n"
            f"Check rollup:\n{check_lines}\n\n"
            "All deterministic gates have passed (PR open, no conflicts, no failing checks).\n"
            "Decide whether to merge now. Answer with EXACTLY one of:\n"
            f"  {_MERGE_TOKEN}\n"
            f"  {_HOLD_TOKEN}: <one-line reason>\n"
            "Merge unless something in the PR state gives a concrete reason to wait."
        )
        result = run_hermes_chat(
            profile=profile,
            user_prompt=prompt,
            cwd=Path(str(worktree)) if worktree else None,
            timeout=120,
        )
        text = (result.raw_output or result.summary or "").strip()
        first_line = text.splitlines()[0].strip() if text else ""
        if first_line.upper().startswith(_MERGE_TOKEN):
            return _MERGE_TOKEN, "", result.cost_usd
        if first_line.upper().startswith(_HOLD_TOKEN):
            reason = first_line[len(_HOLD_TOKEN):].lstrip(" :") or "no reason given"
            return _HOLD_TOKEN, reason, result.cost_usd
        return _HOLD_TOKEN, f"unparseable verdict: {first_line[:80]!r}", result.cost_usd
