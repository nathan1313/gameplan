"""DoOpenspecReadStep + DoOpenspecNewStep — spec↔plan bridge.

Until now the OpenSpec change folders (openspec/changes/<id>/)
were completely manual: the operator hand-wrote spec.md and
hand-wrote plans/<id>.yaml that referenced it. This pair
closes both directions:

- do_openspec_read: read an existing change folder, parse the
  ADDED Requirements + Scenarios into structured form, write to
  state.openspec_requirements and state.openspec_scenarios.

- do_openspec_new: create a new change folder with spec.md from
  structured input (state.openspec_new_requirements).

State keys (do_openspec_read):
    state.openspec_read_name     str (e.g. "add-cross-pr-coordination")
    state.openspec_read_root     str (default: "openspec")

State keys (do_openspec_new):
    state.openspec_new_name              str
    state.openspec_new_title             str
    state.openspec_new_why               str (optional - the "## Why" section)
    state.openspec_new_requirements      list[dict] (each: name, scenarios)
    state.openspec_new_root              str (default: "openspec")

State keys written (via StepResult.data):
    read:   openspec_requirements (list[dict]), openspec_scenarios (list[dict])
    new:    spec_path (absolute), change_dir (absolute)

Outcomes:
    success         read/wrote the change folder
    failure         invalid state, missing dir, malformed spec
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from gameplan.step import Step, StepResult, step


_SCENARIO_HEADER = re.compile(r"^####\s+Scenario:\s*(.+)$")
_REQUIREMENT_HEADER = re.compile(r"^###\s+Requirement:\s*(.+)$")
_ADDED_HEADER = re.compile(r"^##\s+ADDED\s+Requirements\s*$")


def _parse_spec(spec_text: str) -> tuple[list[dict], list[dict]]:
    """Parse a spec.md body into (requirements, scenarios).

    Both lists are flat for easy consumption; scenarios reference
    their parent requirement via the `requirement` key.
    """
    requirements = []
    scenarios = []
    current_req: Optional[dict] = None
    current_scenario: Optional[dict] = None
    in_added = False

    for line in spec_text.splitlines():
        if _ADDED_HEADER.match(line):
            in_added = True
            continue
        if not in_added:
            continue
        if line.startswith("## ") and not _ADDED_HEADER.match(line):
            # Another top-level section like "REMOVED" or "MODIFIED"
            in_added = False
            continue
        m = _REQUIREMENT_HEADER.match(line)
        if m:
            current_req = {"name": m.group(1).strip(), "scenarios": []}
            requirements.append(current_req)
            current_scenario = None
            continue
        m = _SCENARIO_HEADER.match(line)
        if m and current_req is not None:
            current_scenario = {
                "requirement": current_req["name"],
                "name": m.group(1).strip(),
                "when": "",
                "given": "",
                "then": "",
            }
            scenarios.append(current_scenario)
            current_req["scenarios"].append(current_scenario)
            continue
        if current_scenario is not None:
            # Match **WHEN** ... / **GIVEN** ... / **THEN** ... lines
            kw_m = re.match(r"^\*\*(\w+)\*\*\s*(.+)$", line)
            if kw_m:
                key = kw_m.group(1).lower()
                val = kw_m.group(2).strip()
                if key in ("when", "given", "then"):
                    current_scenario[key] = val

    return requirements, scenarios


def _validate_change_name(name: str) -> None:
    """Validate a change name (used for both read and new)."""
    if not name or not isinstance(name, str):
        raise ValueError(f"change name must be non-empty string: {name!r}")
    if name != name.strip():
        raise ValueError(f"change name has leading/trailing whitespace: {name!r}")
    for forbidden in ("/", "\\", "..", "\0"):
        if forbidden in name:
            raise ValueError(f"change name contains forbidden {forbidden!r}: {name!r}")
    if any(c.isspace() or ord(c) < 32 for c in name):
        raise ValueError(f"change name contains whitespace/control char: {name!r}")
    if len(name.encode("utf-8")) > 200:
        raise ValueError(f"change name exceeds 200 bytes: {name!r}")


def _validate_read_state(state: dict) -> StepResult | None:
    name = state.get("openspec_read_name")
    if not name:
        return StepResult.failure(error="openspec_read_name is required")
    if not isinstance(name, str):
        return StepResult.failure(
            error=f"openspec_read_name must be str, got {type(name).__name__}"
        )
    try:
        _validate_change_name(name)
    except ValueError as e:
        return StepResult.failure(error=f"openspec_read_name: {e}")
    root = state.get("openspec_read_root", "openspec")
    if not isinstance(root, str):
        return StepResult.failure(
            error=f"openspec_read_root must be str, got {type(root).__name__}"
        )
    return None


def _validate_new_state(state: dict) -> StepResult | None:
    name = state.get("openspec_new_name")
    if not name:
        return StepResult.failure(error="openspec_new_name is required")
    if not isinstance(name, str):
        return StepResult.failure(
            error=f"openspec_new_name must be str, got {type(name).__name__}"
        )
    try:
        _validate_change_name(name)
    except ValueError as e:
        return StepResult.failure(error=f"openspec_new_name: {e}")

    title = state.get("openspec_new_title")
    if not title or not isinstance(title, str):
        return StepResult.failure(
            error=f"openspec_new_title is required and must be str, got {title!r}"
        )

    reqs = state.get("openspec_new_requirements")
    if not reqs or not isinstance(reqs, list):
        return StepResult.failure(
            error=f"openspec_new_requirements must be a non-empty list, got {type(reqs).__name__}"
        )
    for i, req in enumerate(reqs):
        if not isinstance(req, dict):
            return StepResult.failure(
                error=f"openspec_new_requirements[{i}] must be dict, got {type(req).__name__}"
            )
        if not req.get("name"):
            return StepResult.failure(
                error=f"openspec_new_requirements[{i}] missing 'name'"
            )
        scenarios = req.get("scenarios")
        if not scenarios or not isinstance(scenarios, list):
            return StepResult.failure(
                error=f"openspec_new_requirements[{i}] needs a 'scenarios' list"
            )
        for j, sc in enumerate(scenarios):
            if not isinstance(sc, dict):
                return StepResult.failure(
                    error=f"openspec_new_requirements[{i}].scenarios[{j}] must be dict"
                )
            if not sc.get("when"):
                return StepResult.failure(
                    error=f"openspec_new_requirements[{i}].scenarios[{j}] missing 'when'"
                )

    return None


@step
class DoOpenspecReadStep(Step):
    name = "do_openspec_read"

    def run(self, state: dict, profiles: list) -> StepResult:
        bad = _validate_read_state(state)
        if bad is not None:
            return bad

        root = Path(state.get("openspec_read_root") or "openspec")
        name = state["openspec_read_name"]
        spec_path = root / "changes" / name / "spec.md"

        if not spec_path.exists():
            return StepResult.failure(
                error=f"change folder not found: {spec_path}",
                change_name=name,
                spec_path=str(spec_path),
            )

        try:
            text = spec_path.read_text()
        except OSError as e:
            return StepResult.failure(
                error=f"could not read spec: {e}",
                spec_path=str(spec_path),
            )

        requirements, scenarios = _parse_spec(text)

        return StepResult.success(
            openspec_requirements=requirements,
            openspec_scenarios=scenarios,
            openspec_change_name=name,
            spec_path=str(spec_path),
            requirement_count=len(requirements),
            scenario_count=len(scenarios),
        )


def _format_spec(title: str, why: str, requirements: list[dict]) -> str:
    body = f"# {title}\n\n"
    if why:
        body += f"## Why\n\n{why}\n\n"
    body += "## ADDED Requirements\n\n"
    for req in requirements:
        body += f"### Requirement: {req['name']}\n\n"
        for sc in req.get("scenarios", []):
            body += f"#### Scenario: {sc.get('name', req['name'])}\n\n"
            if sc.get("when"):
                body += f"**WHEN** {sc['when']}\n\n"
            if sc.get("given"):
                body += f"**GIVEN** {sc['given']}\n\n"
            if sc.get("then"):
                body += f"**THEN** {sc['then']}\n\n"
    return body


@step
class DoOpenspecNewStep(Step):
    name = "do_openspec_new"

    def run(self, state: dict, profiles: list) -> StepResult:
        bad = _validate_new_state(state)
        if bad is not None:
            return bad

        root = Path(state.get("openspec_new_root") or "openspec")
        name = state["openspec_new_name"]
        title = state["openspec_new_title"]
        why = state.get("openspec_new_why", "")
        requirements = state["openspec_new_requirements"]

        change_dir = root / "changes" / name
        spec_path = change_dir / "spec.md"

        if change_dir.exists():
            return StepResult.failure(
                error=f"change folder already exists: {change_dir}",
                change_name=name,
                change_dir=str(change_dir),
            )

        try:
            change_dir.mkdir(parents=True)
            spec_path.write_text(_format_spec(title, why, requirements))
        except OSError as e:
            return StepResult.failure(
                error=f"could not write change folder: {e}",
                change_name=name,
                change_dir=str(change_dir),
            )

        return StepResult.success(
            openspec_change_name=name,
            change_dir=str(change_dir),
            spec_path=str(spec_path),
            requirement_count=len(requirements),
            scenario_count=sum(len(r.get("scenarios", [])) for r in requirements),
        )
