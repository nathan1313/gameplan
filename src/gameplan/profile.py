"""Profile — a swappable model + system prompt + prompt template bundle.

A profile declares what model to call, how to talk to it, and what
budget cap to enforce. Gameplans reference profiles by name; the
runner loads the YAML, instantiates hermes chat with the right
provider/model, and tracks cost against the budget.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml


def _parse_hive(raw: Any) -> Optional[HiveConfig]:
    """Parse the `hive:` block. Tolerant: unknown keys ignored,
    worker entries may be plain strings (role defaults to "")."""
    if not isinstance(raw, dict):
        return None
    workers: list[HiveWorker] = []
    for w in raw.get("workers") or []:
        if isinstance(w, str):
            workers.append(HiveWorker(profile=w))
        elif isinstance(w, dict) and w.get("profile"):
            workers.append(HiveWorker(profile=str(w["profile"]), role=str(w.get("role", ""))))
    try:
        max_rounds = int(raw.get("max_rounds", 6))
    except (TypeError, ValueError):
        max_rounds = 6
    return HiveConfig(manager=str(raw.get("manager", "")), workers=workers, max_rounds=max_rounds)


@dataclass
class HiveWorker:
    """One worker member of a hive: a profile name + a role label
    appended to the task prompt (the worker's own system_prompt is
    the role's flavor)."""

    profile: str
    role: str = ""


@dataclass
class HiveConfig:
    """A hive: workers run the step prompt in parallel, the manager
    synthesizes their outputs into the final result. `manager` is a
    profile NAME whose model is used for the synthesis call; the
    hive profile's own system_prompt governs the manager's output
    contract.

    max_rounds bounds the manager loop: after the round-0 fan-out,
    the manager may delegate/re-delegate to workers (their sessions
    persist) up to this many rounds before a forced synthesis."""

    manager: str
    workers: list[HiveWorker] = field(default_factory=list)
    max_rounds: int = 6


@dataclass
class Profile:
    """Configuration for a single model + system prompt + budget.

    File format (YAML):
      name: <string>
      model:
        provider: <string>
        id: <string>
        base_url: <string>          # optional
      system_prompt: |
        <multiline string>
      prompt_template: |
        <multiline string with {{state.X}} placeholders>
      budget_usd: <float>         # optional — unset means no cap
                                  # (subscription models: MiniMax/Kimi)
      parameters:                    # optional
        temperature: 0.7
        max_tokens: 8000
      moa:                           # optional Mixture-of-Agents config
        parallel: <bool>
        strategy: <first_success|best_of_n|majority>
    """

    name: str
    model_provider: str
    model_id: str
    model_base_url: Optional[str] = None
    system_prompt: str = ""
    prompt_template: str = ""
    budget_usd: Optional[float] = None  # None = no cap (subscription models)
    parameters: dict[str, Any] = field(default_factory=dict)
    moa: Optional[dict[str, Any]] = None
    hive: Optional[HiveConfig] = None  # parallel workers + manager synthesis
    hermes_profile: Optional[str] = None  # e.g. "openrouter-validator" for credential pooling
    source_path: Optional[Path] = None

    @classmethod
    def from_yaml(cls, path: Path) -> "Profile":
        """Load a profile from a YAML file. Required keys: name, model,
        system_prompt, prompt_template. Optional: model.base_url,
        parameters, moa, budget_usd (defaults to 0.05).

        Returns a Profile even if fields are missing — `validate()`
        catches the missing-field cases. This split lets
        ProfileLoader surface validation errors as `InvalidProfile`
        (a friendlier error) instead of KeyError (a confusing one).
        """
        data = yaml.safe_load(path.read_text())
        model = data.get("model", {}) if isinstance(data, dict) else {}
        hive = _parse_hive(data.get("hive")) if isinstance(data, dict) else None
        return cls(
            name=data.get("name", ""),
            model_provider=model.get("provider", "") if isinstance(model, dict) else "",
            model_id=model.get("id", "") if isinstance(model, dict) else "",
            model_base_url=model.get("base_url") if isinstance(model, dict) else None,
            system_prompt=data.get("system_prompt", "") if isinstance(data, dict) else "",
            prompt_template=data.get("prompt_template", "") if isinstance(data, dict) else "",
            budget_usd=data.get("budget_usd") if isinstance(data, dict) else None,
            parameters=data.get("parameters", {}) if isinstance(data, dict) else {},
            moa=data.get("moa") if isinstance(data, dict) else None,
            hive=hive,
            hermes_profile=data.get("hermes_profile") if isinstance(data, dict) else None,
            source_path=path,
        )

    def to_yaml(self) -> str:
        """Serialize back to YAML."""
        data: dict[str, Any] = {
            "name": self.name,
            "model": {
                "provider": self.model_provider,
                "id": self.model_id,
            },
            "system_prompt": self.system_prompt,
            "prompt_template": self.prompt_template,
        }
        if self.model_base_url:
            data["model"]["base_url"] = self.model_base_url
        if self.budget_usd is not None:
            data["budget_usd"] = self.budget_usd
        if self.parameters:
            data["parameters"] = self.parameters
        if self.moa:
            data["moa"] = self.moa
        if self.hive:
            data["hive"] = {
                "manager": self.hive.manager,
                "workers": [
                    {"profile": w.profile, "role": w.role} for w in self.hive.workers
                ],
            }
            if self.hive.max_rounds != 6:
                data["hive"]["max_rounds"] = self.hive.max_rounds
        if self.hermes_profile:
            data["hermes_profile"] = self.hermes_profile
        return yaml.safe_dump(data, sort_keys=False)

    def validate(self) -> list[str]:
        """Returns list of error messages; empty if valid."""
        errors: list[str] = []
        if not self.name:
            errors.append("name is required")
        # Hive profiles are compositions of other profiles: the
        # manager member supplies the synthesis model, so a hive has
        # no model of its own.
        if self.hive is None:
            if not self.model_provider:
                errors.append("model.provider is required")
            if not self.model_id:
                errors.append("model.id is required")
        else:
            if not self.hive.manager:
                errors.append("hive.manager is required")
            if not self.hive.workers:
                errors.append("hive requires at least one worker")
            if self.hive.max_rounds < 1:
                errors.append(f"hive.max_rounds must be >= 1 (got {self.hive.max_rounds})")
        if not self.system_prompt:
            errors.append("system_prompt is required")
        if not self.prompt_template:
            errors.append("prompt_template is required")
        if self.budget_usd is not None and self.budget_usd < 0:
            errors.append(f"budget_usd must be >= 0 (got {self.budget_usd})")
        if self.moa is not None:
            if not isinstance(self.moa, dict):
                errors.append("moa must be a dict")
            else:
                strategy = self.moa.get("strategy")
                if strategy not in (None, "first_success", "best_of_n", "majority"):
                    errors.append(f"moa.strategy must be first_success|best_of_n|majority (got {strategy!r})")
        return errors

    def render_prompt(self, state: dict[str, Any]) -> str:
        """Substitute {{state.X}} placeholders, including nested keys.

        Uses regex (NOT str.format_map) because agent instructions
        contain literal { and } (JSON snippets, code samples) that
        would crash format_map. Supports dotted paths like
        {{state.issue.title}} by walking the state dict recursively.

        Unknown paths are left as the literal placeholder (operator
        sees them in the prompt for debugging). Literal { } in the
        template (not part of {{...}}) pass through untouched.
        """
        import re

        def lookup(path: str, root: Any) -> Any:
            current = root
            for segment in path.split("."):
                if isinstance(current, dict) and segment in current:
                    current = current[segment]
                else:
                    return None  # missing intermediate → keep placeholder
            return current

        def replace(match: re.Match) -> str:
            inner = match.group(1).strip()
            if not inner.startswith("state."):
                # Non-state placeholder (e.g. {{foo}}): keep literal
                return match.group(0)
            path = inner[len("state."):]
            value = lookup(path, state)
            if value is None:
                return match.group(0)
            return str(value)

        return re.sub(r"\{\{\s*(state\.[\w.]+|[^}]+?)\s*\}\}", replace, self.prompt_template)


# Avoid circular import at module level
_PROFILE_VALID_MODES = {"first_success", "best_of_n", "majority"}
