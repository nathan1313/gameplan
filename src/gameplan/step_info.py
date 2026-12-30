"""Step info: surface each registered step's contract for the operator.

Issue #103 — `gameplan step info <name>` prints a one-screen summary
of what a step does, what it expects from the model, and what it
returns. The output is intended for:

- The operator who hits `parse_miss` and wants to know "what exactly
  was this step supposed to emit?"
- The Tauri GUI's DAG editor, where each step node shows a "?" tooltip
  with the same content (driven by the `--json` mode).

Convention:
- Step classes MAY declare a class attribute `EXPECTED_OUTCOMES:
  tuple[str, ...]` listing the OUTCOME values the model is asked to
  emit. The first paragraph of the class docstring is the description.
- The default `EXPECTED_OUTCOMES` is `("success", "failure")` — the
  runner's `Outcome` vocabulary. Steps that ask the model for a more
  specific contract override this with the actual strings they parse
  (e.g. `("fixed", "already-fixed", "cannot-fix", "needs_human")`).
"""

from __future__ import annotations

import importlib
import inspect
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from gameplan import steps as _steps  # noqa: F401  -- registers all built-in steps
from gameplan.step import Step, get_step_class


# Default OUTCOME vocabulary for steps that don't declare EXPECTED_OUTCOMES.
# Matches the runner's classification (see runner.py outcome handling).
_DEFAULT_OUTCOMES: tuple[str, ...] = ("success", "failure", "needs_human")


@dataclass
class StepInfo:
    """Human + machine-readable summary of one step.

    Same shape used by both the CLI text output and the GUI's tooltip
    payload (`--json` emits this as a JSON document).

    Fields:
    - name: registry identifier (snake_case)
    - class_name: Python class name (CamelCase)
    - module: dotted path to the module (e.g. gameplan.steps.do_attempt_fix)
    - description: first paragraph of the class docstring (no leading
      "ClassName —" prefix); falls back to "(no description)" if missing.
    - expected_outcomes: tuple of OUTCOME values the model is asked to
      emit. Defaults to ("success", "failure", "needs_human") for steps
      that don't declare EXPECTED_OUTCOMES.
    - parameters: list of state keys the step reads (best-effort, parsed
      from `{{state.X}}` references in the prompt_template hint OR
      parsed from `state.get(...)` patterns in the run() method body).
      Empty list when not detectable.
    - return_value: short description of the StepResult's outcome/data
      vocabulary. Today always a constant string ("StepResult with
      outcome in {expected_outcomes}"); kept as a field so the GUI
      has a stable contract even if we add structured return metadata
      later.
    - retry_policy_hint: how the runner treats this step's outcome.
      Today a constant string pointing at the plan-level `retry_on:`
      knob. The hint lives here so the operator knows to look in the
      plan YAML, not the step class.
    - source_path: absolute path to the .py file the class lives in
      (or None if it can't be determined — happens for steps defined
      dynamically).
    """
    name: str
    class_name: str
    module: str
    description: str
    expected_outcomes: list[str] = field(default_factory=list)
    parameters: list[str] = field(default_factory=list)
    return_value: str = ""
    retry_policy_hint: str = ""
    source_path: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _first_docstring_paragraph(*docs: Optional[str]) -> str:
    """Extract the first paragraph from a docstring.

    Accepts multiple docstrings (class, module) and uses the first
    non-empty one. Strips the leading "ClassName — " preamble if
    present (gameplan's style: "DoAttemptFixStep — run one coder to
    attempt the fix."). Returns "(no description)" if every input is
    empty.
    """
    for doc in docs:
        if not doc:
            continue
        # Drop leading "ClassName — " or "ClassName - " if present.
        cleaned = re.sub(r"^[A-Z][A-Za-z0-9]*Step\s*[—\-]\s*", "", doc.strip())
        # First paragraph = text up to the first blank line.
        parts = cleaned.split("\n\n", 1)
        para = parts[0].strip()
        if para:
            # Squeeze whitespace within a paragraph to a single space
            # so the CLI's indented output stays readable.
            return re.sub(r"\s+", " ", para)
    return "(no description)"


def _collect_parameters(step_cls: type) -> list[str]:
    """Best-effort: list of state keys the step reads.

    We scan the entire module source for `state.get("...")` and
    `state["..."]` patterns. The class-level `run()` is usually a
    thin wrapper that delegates to module-level helpers (`_attempt_one`,
    `_render_prompt`, etc.), so scanning just `run()` misses most of
    the accesses. Scanning the module catches everything.

    Heuristic — dynamic access (e.g. `state[step_id + "_summary"]`)
    won't be detected. The purpose is to surface "what input does this
    step need?" not to replace reading the source.

    Returns a sorted, de-duplicated list of parameter names.
    """
    module_name = step_cls.__module__
    try:
        mod = importlib.import_module(module_name)
    except Exception:
        return []
    try:
        mod_src = inspect.getsource(mod)
    except (OSError, TypeError):
        return []
    keys: set[str] = set()
    for pattern in (r'state\.get\(\s*["\']([^"\']+)["\']', r'state\[\s*["\']([^"\']+)["\']\s*\]'):
        for m in re.finditer(pattern, mod_src):
            keys.add(m.group(1))
    return sorted(keys)


def _resolve_source_path(step_cls: type) -> Optional[str]:
    try:
        path = inspect.getfile(step_cls)
    except (OSError, TypeError):
        return None
    return str(Path(path).resolve())


def step_info(name: str) -> StepInfo:
    """Build a StepInfo for the registered step `name`.

    Raises KeyError (via get_step_class) if the step isn't registered.
    Caller should catch and translate to a clean CLI error.
    """
    cls = get_step_class(name)
    module = cls.__module__
    # Import the module so we can read its docstring as a fallback when
    # the class itself has no docstring (gameplan's convention: the
    # module-level docstring describes the step; the class is bare).
    try:
        mod_obj = importlib.import_module(module)
    except Exception:
        mod_obj = None
    description = _first_docstring_paragraph(cls.__doc__, getattr(mod_obj, "__doc__", None))
    expected = getattr(cls, "EXPECTED_OUTCOMES", _DEFAULT_OUTCOMES)
    # Coerce to list for JSON friendliness; tolerate non-tuple declarations.
    if not isinstance(expected, (tuple, list)):
        expected = (str(expected),)
    else:
        expected = tuple(expected)
    parameters = _collect_parameters(cls)
    return_value = (
        f"StepResult with outcome in {{{', '.join(expected)}}}"
    )
    retry_policy_hint = (
        "Plan YAML controls retries via `retry_on:` on the step's entry. "
        "The runner's default is to NOT retry on `failure` unless "
        "the step declares it via `retry_on: [parse_miss, infra_failure]`."
    )
    return StepInfo(
        name=name,
        class_name=cls.__name__,
        module=module,
        description=description,
        expected_outcomes=list(expected),
        parameters=parameters,
        return_value=return_value,
        retry_policy_hint=retry_policy_hint,
        source_path=_resolve_source_path(cls),
    )


def all_step_info() -> list[StepInfo]:
    """Build StepInfo for every registered step, in registration order."""
    from gameplan.step import all_step_names
    out: list[StepInfo] = []
    for name in all_step_names():
        try:
            out.append(step_info(name))
        except Exception:
            # A broken step class shouldn't take down the whole list.
            # Skip and continue; the operator can use `step info <name>`
            # to inspect the broken one specifically.
            continue
    return out


# -----------------------------------------------------------------
# Pretty-printing (CLI text output)
# -----------------------------------------------------------------


def format_step_info_text(info: StepInfo) -> str:
    """Render `StepInfo` for the operator's terminal.

    Layout: header (name + class + module + source), description
    paragraph, expected outcomes (greppable prefix), parameters list,
    return value, retry-policy hint.

    Color is avoided (CI / SSH / piped to tee should all be safe).
    """
    lines: list[str] = []
    lines.append(f"STEP {info.name}")
    lines.append(f"  class:      {info.class_name}")
    lines.append(f"  module:     {info.module}")
    if info.source_path:
        lines.append(f"  source:     {info.source_path}")
    lines.append("")
    lines.append("Description:")
    # Indent description paragraphs by 2 spaces for visual hierarchy.
    for para in info.description.split("\n\n"):
        for ln in para.splitlines() or [""]:
            lines.append(f"  {ln}")
    lines.append("")
    lines.append("Expected outcomes (what the model is asked to emit):")
    for o in info.expected_outcomes:
        lines.append(f"  - {o}")
    lines.append("")
    lines.append("Parameters expected in state:")
    if info.parameters:
        for p in info.parameters:
            lines.append(f"  - state.{p}")
    else:
        lines.append("  (none detected — step does not pull named keys from state)")
    lines.append("")
    lines.append(f"Return value: {info.return_value}")
    lines.append("")
    lines.append(f"Retry policy: {info.retry_policy_hint}")
    return "\n".join(lines)
