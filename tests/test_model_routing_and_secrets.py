"""Tests for gameplan.model_routing and gameplan.load_secrets."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from gameplan.model_routing import is_route_allowed, is_subscription_model


# --- is_subscription_model ---

def test_minimax_is_subscription():
    """minimax/MiniMax/M2/M3 are subscription."""
    assert is_subscription_model("minimax-M3")
    assert is_subscription_model("MiniMax")
    assert is_subscription_model("minimaxi")


def test_kimi_is_subscription():
    """kimi-* are subscription."""
    assert is_subscription_model("kimi-K2.5")
    assert is_subscription_model("kimi-K2.7-coder")
    assert is_subscription_model("Kimi")


def test_other_models_are_not_subscription():
    """Non-MiniMax/non-Kimi models are not subscription."""
    assert not is_subscription_model("deepseek-v3")
    assert not is_subscription_model("claude-sonnet")
    assert not is_subscription_model("gpt-4")


# --- is_route_allowed ---

def test_minimax_via_openrouter_blocked():
    """minimax via openrouter is blocked with loud reason."""
    allowed, reason = is_route_allowed("openrouter", "minimax-M3")
    assert not allowed
    assert "subscription model" in reason
    assert "openrouter" in reason


def test_kimi_via_openrouter_blocked():
    """Kimi via openrouter is blocked."""
    allowed, reason = is_route_allowed("openrouter", "kimi-K2.5")
    assert not allowed
    assert "subscription model" in reason


def test_minimax_via_direct_provider_allowed():
    """minimax via minimax-oauth is fine."""
    allowed, reason = is_route_allowed("minimax-oauth", "minimax-M3")
    assert allowed
    assert reason == ""


def test_kimi_via_direct_provider_allowed():
    """Kimi via moonshot-kimi is fine."""
    allowed, reason = is_route_allowed("moonshot-kimi", "kimi-K2.5")
    assert allowed
    assert reason == ""


def test_deepseek_via_openrouter_allowed():
    """Non-subscription models via openrouter are allowed."""
    allowed, reason = is_route_allowed("openrouter", "deepseek-v3")
    assert allowed
    assert reason == ""


def test_claude_via_anthropic_blocked():
    """CLAUDE BLOCKED: any Claude variant is rejected, no provider."""
    allowed, reason = is_route_allowed("anthropic", "claude-sonnet")
    assert not allowed
    assert "CLAUDE BLOCKED" in reason


def test_claude_via_openrouter_blocked():
    """CLAUDE BLOCKED: even via openrouter pass-through."""
    allowed, reason = is_route_allowed("openrouter", "claude-3-opus")
    assert not allowed
    assert "CLAUDE BLOCKED" in reason


def test_anthropic_provider_blocked_even_with_non_claude_model():
    """ANTHROPIC PROVIDER BLOCKED: provider='anthropic' rejected regardless of model_id."""
    allowed, reason = is_route_allowed("anthropic", "unknown-model")
    assert not allowed
    assert "ANTHROPIC PROVIDER BLOCKED" in reason


def test_anthropic_prefix_in_model_id_blocked():
    """anthropic/claude-xyz style model IDs are blocked too."""
    allowed, reason = is_route_allowed("openrouter", "anthropic/claude-instant-v1")
    assert not allowed
    assert "CLAUDE BLOCKED" in reason


def test_openai_provider_allowed():
    """OpenAI provider is allowed (gpt-* is fine here per project policy)."""
    allowed, reason = is_route_allowed("openai", "gpt-4o")
    assert allowed
    assert reason == ""


def test_unknown_provider_allowed_with_blank_reason():
    """Unknown providers are allowed (caller decides)."""
    allowed, reason = is_route_allowed("experimental-provider", "any-non-claude-model")
    assert allowed
    assert reason == ""


# --- load_secrets ---

def test_load_secrets_loads_from_first_existing_file(tmp_path):
    """load_once loads keys from the first existing file in the chain."""
    env_file = tmp_path / ".env.secrets"
    env_file.write_text("OPENROUTER_API_KEY=test-load-secrets-123\n")
    # Pre-clear
    os.environ.pop("OPENROUTER_API_KEY", None)
    # Patch env chain to point at tmp_path
    from gameplan import load_secrets
    original_chain = list(load_secrets.ENV_CHAIN)
    load_secrets.ENV_CHAIN = [env_file]
    try:
        loaded = load_secrets.load_once(verbose=False)
    finally:
        load_secrets.ENV_CHAIN = original_chain
    assert "OPENROUTER_API_KEY" in loaded
    assert os.environ.get("OPENROUTER_API_KEY") == "test-load-secrets-123"


def test_load_secrets_preserves_existing_env():
    """Already-set env vars are NOT overwritten."""
    from gameplan import load_secrets
    env_file = Path("/tmp") / "test_env_secrets.fake"
    env_file.write_text("OPENROUTER_API_KEY=from-file\n")
    original_chain = list(load_secrets.ENV_CHAIN)
    load_secrets.ENV_CHAIN = [env_file]
    os.environ["OPENROUTER_API_KEY"] = "from-existing-env"
    try:
        loaded = load_secrets.load_once(verbose=False)
        existing_value = os.environ.get("OPENROUTER_API_KEY")
    finally:
        load_secrets.ENV_CHAIN = original_chain
        os.environ.pop("OPENROUTER_API_KEY", None)
        env_file.unlink(missing_ok=True)
    assert "OPENROUTER_API_KEY" not in loaded  # not loaded because already set
    # Existing value preserved
    assert existing_value == "from-existing-env"


def test_load_secrets_skips_blank_lines_and_comments(tmp_path):
    """Empty lines and # comments are skipped."""
    from gameplan import load_secrets
    env_file = tmp_path / ".env.secrets"
    env_file.write_text(
        "# This is a comment\n"
        "\n"
        "OPENROUTER_API_KEY=test-key\n"
        "# another comment\n"
    )
    original_chain = list(load_secrets.ENV_CHAIN)
    load_secrets.ENV_CHAIN = [env_file]
    os.environ.pop("OPENROUTER_API_KEY", None)
    try:
        loaded = load_secrets.load_once(verbose=False)
    finally:
        load_secrets.ENV_CHAIN = original_chain
    assert "OPENROUTER_API_KEY" in loaded


def test_load_secrets_returns_empty_when_no_files_exist(tmp_path):
    """If no file in chain exists, no keys loaded."""
    from gameplan import load_secrets
    # All non-existent paths
    original_chain = list(load_secrets.ENV_CHAIN)
    load_secrets.ENV_CHAIN = [
        tmp_path / "none1",
        tmp_path / "none2",
    ]
    try:
        loaded = load_secrets.load_once(verbose=False)
    finally:
        load_secrets.ENV_CHAIN = original_chain
    assert loaded == []