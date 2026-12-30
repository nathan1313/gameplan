"""Minimal tests for gameplan.step — only the pure parts (no registry dependency)."""

from __future__ import annotations

import pytest

from gameplan.step import Step, StepResult, step, clear_registry_for_tests


# --- StepResult ---

def test_stepresult_success_factory():
    """StepResult.success overrides outcome to 'success', stores kwargs in data."""
    r = StepResult.success(outcome="hello", branch="x")
    assert r.outcome == "success"
    assert r.data == {"outcome": "hello", "branch": "x"}


def test_stepresult_failure_factory():
    r = StepResult.failure(error="boom", attempt=3)
    assert r.outcome == "failure"
    assert r.data == {"error": "boom", "attempt": 3}


def test_stepresult_needs_human_factory():
    r = StepResult.needs_human(reason="needs review")
    assert r.outcome == "needs_human"
    assert r.data == {"reason": "needs review"}


def test_stepresult_dataclass_fields():
    r = StepResult(outcome="success", data={"foo": "bar"})
    assert r.outcome == "success"
    assert r.data == {"foo": "bar"}


def test_stepresult_round_trip():
    r = StepResult.success(outcome="yes", extra="val")
    d = {"outcome": "yes", "extra": "val"}
    assert r.data == d


def test_step_abstract_has_name():
    """Step declares name as an abstract property; can't instantiate directly."""
    with pytest.raises(TypeError):
        Step()


def test_step_abstract_has_run():
    """Step declares run as an abstract method; can't instantiate directly."""
    with pytest.raises(TypeError):
        Step()


# --- @step decorator name validation ---


# Module-level cleanup was REMOVED. It used to be an
# `autouse=True` function-scoped fixture that cleared the
# registry after every individual test. That bled into other
# test modules that rely on side-effect registration at import
# time (e.g. test_steps/test_fetch_issue.py uses steps that
# register when gameplan.step is first imported). The
# `TestStepDecoratorNameValidation` class below needs clean
# state for its tests — it scopes its own cleanup to the class
# only via the `_clear_registry_in_class` fixture.


class TestStepDecoratorNameValidation:
    """Tests for @step decorator name validation (issue #251)."""

    @pytest.fixture(autouse=True)
    def _save_and_restore_registry(self):
        """Snapshot the registry around each test in this class.

        Saves the registry's state on entry, restores on exit.
        Tests in other modules (e.g. test_steps/*) rely on the
        registry being populated by `import gameplan.steps`
        side-effects — clearing it (even temporarily) breaks
        them because their imports already ran.

        Scoped to this class only — the module-level cleanup
        was removed because it leaked into other test modules
        (see comment at the top of this file).
        """
        from gameplan.step import _REGISTRY
        saved = dict(_REGISTRY)
        clear_registry_for_tests()
        try:
            yield
        finally:
            _REGISTRY.clear()
            _REGISTRY.update(saved)

    def test_decorator_rejects_empty_name(self):
        """@step class Foo: name = "" raises ValueError at class definition time."""

        with pytest.raises(ValueError, match="must declare a non-empty string"):
            @step
            class Foo(Step):
                name = ""

    def test_decorator_rejects_whitespace_only_name(self):
        """@step class Foo: name = "   " raises ValueError."""

        with pytest.raises(ValueError, match="must declare a non-empty string"):
            @step
            class Foo(Step):
                name = "   "

    def test_decorator_rejects_non_string_name(self):
        """@step class Foo: name = 123 raises ValueError (must be str)."""

        with pytest.raises(ValueError, match="must declare a non-empty string"):
            @step
            class Foo(Step):
                name = 123

    def test_decorator_strips_whitespace_from_valid_name(self):
        """@step class Foo: name = "  valid_name  " works, registered as "valid_name"."""

        @step
        class Foo(Step):
            name = "  valid_name  "

        # The name attribute should be stripped
        assert Foo.name == "valid_name"
        # The registry should use the stripped name
        from gameplan.step import get_step_class
        assert get_step_class("valid_name") is Foo