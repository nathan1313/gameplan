"""Step ABC + @step decorator + step registry.

A Step is a Python class that subclasses `Step` and overrides
`run()`. Each step gets a class-level `name` (the registered
identifier the runner uses to look it up) and a `run(state,
profiles) -> StepResult` method.

The @step decorator validates that the subclass declares `name`
and registers it in the global step registry. This makes step
discovery automatic (importing the module registers everything)
and prevents duplicate registrations.

Steps are pure-ish: they mutate `state` in place but should not
hold external state. The runner wraps each step in logging,
cost-tracking, and retry-on-failure.

The step registry is module-global. Importing a step module
registers its steps. This is intentional — the runner discovers
steps at startup via `all_step_names()`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class StepResult:
    """One step's return value. The runner merges this into state.steps."""

    outcome: str  # "success" | "failure" | "needs_human"
    data: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def success(cls, **data: Any) -> "StepResult":
        return cls(outcome="success", data=data)

    @classmethod
    def failure(cls, **data: Any) -> "StepResult":
        return cls(outcome="failure", data=data)

    @classmethod
    def needs_human(cls, **data: Any) -> "StepResult":
        return cls(outcome="needs_human", data=data)


class Step(ABC):
    """Abstract base for steps. Subclasses declare a class-level
    `name` and override `run(state, profiles) -> StepResult`.

    Convention: subclass class name is CamelCase ending in "Step"
    (e.g. `FetchIssueStep`, `DoAttemptFixStep`). The `name` is the
    snake_case identifier used in plan YAML files (e.g. "fetch_issue").
    """

    @property
    @abstractmethod
    def name(self) -> str:
        ...

    @abstractmethod
    def run(
        self,
        state: dict[str, Any],
        profiles: list[Any],
    ) -> StepResult:
        """Execute the step.

        state: the RunState-style dict (read-only fields like issue,
        branch; mutable fields the next steps may consume).
        profiles: list of loaded Profile instances from the plan.
        For MoA, the step picks which profile to use (or fires
        multiple sequentially with the first_success strategy).
        Returns StepResult; the runner merges data into state.
        """
        ...


# ----- Decorator + registry -----

_REGISTRY: dict[str, type[Step]] = {}


def step(cls: type) -> type:
    """Class decorator that registers a Step subclass.

    Validates:
    - cls subclasses Step (raises TypeError otherwise)
    - cls declares class-level `name` (raises TypeError otherwise)
    - name not already registered (raises ValueError to catch copy-paste)

    Returns cls unchanged.
    """
    if not isinstance(cls, type) or not issubclass(cls, Step):
        raise TypeError(
            f"{cls if isinstance(cls, type) else type(cls).__name__} "
            f"must subclass Step to use @step"
        )
    name = getattr(cls, "name", None)
    if not isinstance(name, str) or not name.strip():
        raise ValueError(
            f"Step class {cls.__name__!r} must declare a non-empty string `name` "
            f"(after stripping whitespace). Got: {name!r}"
        )
    name = name.strip()  # canonicalize
    # Use the stripped name for the registry:
    setattr(cls, "name", name)
    existing = _REGISTRY.get(name)
    if existing is not None and existing is not cls:
        raise ValueError(f"Duplicate step name: {name!r}")
    _REGISTRY[name] = cls
    return cls


def get_step_class(name: str) -> type[Step]:
    """Look up a registered Step class by name. Raises KeyError if not found."""
    if name not in _REGISTRY:
        raise KeyError(
            f"step not registered: {name!r} "
            f"(registered: {sorted(_REGISTRY.keys())})"
        )
    return _REGISTRY[name]


def instantiate_step(name: str) -> Step:
    """Look up + instantiate. Returns a Step instance."""
    return get_step_class(name)()


def all_step_names() -> list[str]:
    """Sorted list of registered step names."""
    return sorted(_REGISTRY.keys())


def clear_registry_for_tests() -> None:
    """Drop all registered steps. Tests only — never call from app code."""
    _REGISTRY.clear()
