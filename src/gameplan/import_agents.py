"""import_agents — borrow crewai-pipeline agents as gameplan profiles.

Reads the old orchestrator's config/agents.yaml and emits gameplan
Profile objects. Two agent families:

- deep_path specialists (codebase-scout, pattern-finder,
  edge-case-finder): each carries a full `prompt_focus` block —
  these are read-only research roles and drop straight into a hive
  as workers. The old pipeline even wrote their findings to a
  `.hive/` directory; they were hive workers before gameplan had
  the word.
- role agents (coder chain, tester, validator, verifier, reframe,
  fast_coder, ac_check): agents.yaml has model config but their
  prompts live in flow code. Imported as skeletal profiles the
  operator refines in the GUI editor.

Provider ids differ between the two systems; PROVIDER_MAP translates
crewai-pipeline ids to the gameplan/hermes catalog ids.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import yaml

from gameplan.profile import Profile

# crewai-pipeline provider id → gameplan/hermes catalog id.
PROVIDER_MAP = {
    "minimax-oauth": "minimax",
    "kimi-coding": "kimi-for-coding",
    "openrouter": "openrouter",
}

# Read-only constraint block appended to every specialist prompt —
# mirrors the old pipeline's invocation contract (ticket_flow
# _build_specialist_prompt: findings only, no file modification).
_SPECIALIST_CONSTRAINTS = """\

Constraints:
 - Do NOT modify any files in the repo. Investigation only.
 - Do NOT create branches or commits.
 - Output a single markdown report. No JSON, no code blocks longer than 5 lines."""

# Role agents get a skeletal prompt: their real prompts live in the
# old flow's Python (ticket_flow._build_fix_prompt etc.) and are NOT
# in agents.yaml. The skeleton states the role honestly; the
# operator refines in the editor.
_ROLE_SKELETON = """\
You are the {role} for the {repo} pipeline. (Imported from
crewai-pipeline agents.yaml — refine this prompt in the editor;
the original lived in flow code, not config.)

End your answer with EXACTLY these lines:
OUTCOME: <role-appropriate verdict>
BRANCH: <branch-name> (when applicable)"""

_ISSUE_TEMPLATE = """\
REPO: {{state.repo}}
ISSUE: #{{state.issue_number}}
TITLE: {{state.issue.title}}

BODY:
{{state.issue.body}}
"""


def _model_from(cfg: dict[str, Any]) -> tuple[str, str, Optional[str]]:
    """(provider, model_id, base_url) with the provider id mapped."""
    raw = cfg.get("provider", "") or ""
    provider = PROVIDER_MAP.get(raw, raw)
    return provider, cfg.get("model", "") or "", cfg.get("base_url")


def specialist_profiles(
    doc: dict[str, Any], project: str, shared: bool = False
) -> list[Profile]:
    """One profile per deep_path specialist for `project`.

    shared=True drops the `<project>-` name prefix — the specialist
    prompts in the wild are byte-identical across projects (verified
    2026-09-10: all four projects carry the same prompt_focus and
    model config), so one shared set beats N duplicates.
    """
    out: list[Profile] = []
    specialists = (
        doc.get("projects", {})
        .get(project, {})
        .get("deep_path", {})
        .get("specialists", [])
    )
    for spec in specialists:
        name = spec.get("name")
        if not name:
            continue
        provider, model_id, base_url = _model_from(spec)
        focus = str(spec.get("prompt_focus", "")).strip()
        out.append(
            Profile(
                name=name if shared else f"{project}-{name}",
                model_provider=provider,
                model_id=model_id,
                model_base_url=base_url,
                system_prompt=focus + _SPECIALIST_CONSTRAINTS,
                prompt_template=_ISSUE_TEMPLATE,
            )
        )
    return out


def role_profiles(doc: dict[str, Any], project: str) -> list[Profile]:
    """One skeletal profile per role agent for `project`.

    Handles the shape variance: coder/fast_coder are LISTS (the
    escalation chain), the rest are single mappings.
    """
    out: list[Profile] = []
    agents = doc.get("projects", {}).get(project, {}).get("agents", {})
    repo = doc.get("projects", {}).get(project, {}).get("repo", project)
    for role, cfg in agents.items():
        entries = cfg if isinstance(cfg, list) else [cfg]
        for i, entry in enumerate(entries):
            if not isinstance(entry, dict) or not entry.get("profile"):
                continue
            provider, model_id, base_url = _model_from(entry)
            # Chain entries share the role name; suffix the position
            # so attempt 2 doesn't clobber attempt 1.
            suffix = "" if i == 0 else f"-{i + 1}"
            out.append(
                Profile(
                    name=f"{entry['profile']}{suffix}",
                    model_provider=provider,
                    model_id=model_id,
                    model_base_url=base_url,
                    system_prompt=_ROLE_SKELETON.format(role=role, repo=repo),
                    prompt_template=_ISSUE_TEMPLATE,
                )
            )
    return out


def import_agents(
    agents_yaml: Path,
    project: str,
    include_specialists: bool = True,
    include_roles: bool = False,
    shared: bool = False,
) -> list[Profile]:
    """Parse agents.yaml and return the profiles for `project`.

    Defaults to specialists only — they carry real prompts; role
    skeletons are opt-in (--roles).
    """
    doc = yaml.safe_load(agents_yaml.read_text())
    if not isinstance(doc, dict) or project not in doc.get("projects", {}):
        available = sorted((doc or {}).get("projects", {}).keys()) if isinstance(doc, dict) else []
        raise ValueError(
            f"project {project!r} not in {agents_yaml} (available: {', '.join(available)})"
        )
    out: list[Profile] = []
    if include_specialists:
        out.extend(specialist_profiles(doc, project, shared=shared))
    if include_roles:
        out.extend(role_profiles(doc, project))
    return out
