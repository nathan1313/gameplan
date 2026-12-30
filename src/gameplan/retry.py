"""Retry policy — extracted decision logic for retryable failures.

Each step declares its retry behavior via a RetryPolicy. The runner
applies the policy, not the step body. This decouples retry from
the verb on state.

Why: legacy code inlined retry logic inside do_attempt_fix with
multiple guards (sector-specific flags, same-model-retry, etc.).
Gameplan uses one RetryPolicy with declarative retry_on categories.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class RetryPolicy:
    """Retry configuration for a step.

    Defaults: max_attempts=1 (no retry). retry_on is empty.
    Step authors declare their behavior by instantiating a policy:
        policy = RetryPolicy(max_attempts=3, retry_on=["parse_miss", "infra_failure"])
    """
    max_attempts: int = 1
    retry_on: list[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.retry_on is None:
            self.retry_on = []

    def should_retry(self, current_attempt: int, error_category: str | None) -> bool:
        """Return True if the runner should retry this failure.

        A failure with no declared error_category is always treated
        as retryable if retry_on has any entries (the legacy behavior
        — failures without categorization get one retry by default).
        A failure with a declared error_category is retryable only
        if that category is in retry_on.
        """
        if current_attempt >= self.max_attempts:
            return False
        if not self.retry_on:
            return False
        if error_category is None:
            return True
        return error_category in self.retry_on


# Pre-built policies matching common cases:
POLICY_DEFAULT = RetryPolicy()  # no retries
POLICY_INFRA = RetryPolicy(max_attempts=3, retry_on=["infra_failure"])
POLICY_PARSEMISS = RetryPolicy(max_attempts=2, retry_on=["parse_miss"])
POLICY_FULL = RetryPolicy(
    max_attempts=3,
    retry_on=["parse_miss", "infra_failure"],
)


# Standard category constants (strings) for error categorization:
CAT_INFRA = "infra_failure"
CAT_PARSEMISS = "parse_miss"
CAT_VALIDATION = "validation_rejected"
CAT_CIRCUIT = "circuit_breaker"