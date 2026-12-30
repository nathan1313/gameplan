"""model routing — direct paths for subscription models, OpenRouter for fallback.

Subscription models MUST go direct (not through OpenRouter):
- minimax/* (MiniMax subscription)
- kimi/* (Kimi subscription)

HARD BLOCK (user directive 2026-09-02): Claude is not used at all
in this project. Direct or via openrouter, both blocked.
- claude-*
- anthropic/*

OpenRouter pass-through is reserved for:
- openrouter/* explicit route
- AND models with no direct-API alternative (community fine-tunes,
  free-tier hosted models the user explicitly picks)

This module is consulted by hermes before each call. A profile
that names a subscription model via openrouter.*.id is BLOCKED
loudly — the operator gets a clear error rather than a silent
double-billed surprise. Claude is rejected everywhere.
"""

from __future__ import annotations

import re

# Subscription models — direct path only.
SUBSCRIPTION_MODELS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^minimax", re.IGNORECASE),
    re.compile(r"^minimaxi", re.IGNORECASE),
    re.compile(r"^kimi", re.IGNORECASE),
)

# HARD BLOCK: Claude is never used in this project (user directive).
# Any provider, any variant, any time. Match claude-*, anthropic/*,
# and any other shape the Anthropic surface might appear under.
CLAUDE_MODELS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^claude", re.IGNORECASE),
    re.compile(r"^anthropic", re.IGNORECASE),
)


def is_subscription_model(model_id: str) -> bool:
    """True if model_id matches any subscription tier."""
    return any(p.match(model_id) for p in SUBSCRIPTION_MODELS)


def is_claude_model(model_id: str) -> bool:
    """True if model_id is a Claude variant.

    Used for the hard block — Claude is never used in this project.
    """
    return any(p.match(model_id) for p in CLAUDE_MODELS)


def is_route_allowed(provider: str, model_id: str) -> tuple[bool, str]:
    """Return (allowed, reason). reason is empty when allowed.

    Hard block: any Claude variant via any provider is rejected.
    Subscription models must use their direct provider, not openrouter.
    """
    # Hard block first — Claude never, anywhere.
    if is_claude_model(model_id):
        return False, (
            f"CLAUDE BLOCKED: model {model_id!r} rejected by route guard. "
            f"This project does not use Claude (direct or via openrouter). "
            f"Pick a different model — see memory note 'NEVER use Anthropic/Claude models.'"
        )
    # Subscription models must use their direct provider, not openrouter.
    if provider == "openrouter" and is_subscription_model(model_id):
        return False, (
            f"subscription model {model_id!r} routed via openrouter — "
            f"must use direct provider instead "
            f"(provider=minimax-oauth or provider=moonshot-kimi)"
        )
    # Anthropic as a provider is also blocked (same family as Claude).
    if provider == "anthropic":
        return False, (
            f"ANTHROPIC PROVIDER BLOCKED: provider={provider!r} rejected. "
            f"This project does not use Claude — provider 'anthropic' is rejected. "
            f"Use minimax-oauth / moonshot-kimi / openrouter instead."
        )
    # Direct providers can use anything they natively serve.
    if provider in ("minimax-oauth", "moonshot-kimi", "openai"):
        return True, ""
    # OpenRouter only allowed for non-subscription models.
    if provider == "openrouter":
        return True, ""
    # Unknown provider — let it through (caller decides).
    return True, ""