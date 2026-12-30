"""Step-result adapter — normalizes typed + generic Result objects to dict.

Each step returns a typed Result (FetchIssueResult, AttemptFixResult, ...)
or a generic StepResult (the legacy shape). The runner stores results
in state.steps[step.id] for run-history. Both shapes must be coerced
to a common dict form before storing.

This is the single place where the typed Result structs meet the
generic step-history record. Keeps the runner unaware of which step
shape it's dealing with.
"""

from __future__ import annotations

from dataclasses import asdict, fields, is_dataclass
from typing import Any


def as_step_record(result: Any) -> dict[str, Any]:
    """Convert any step result into a dict that has at least 'outcome'.

    Accepts:
    - Typed Result (e.g. FetchIssueResult) — dataclass
    - Generic StepResult — dataclass with .data dict
    - Plain dict (e.g. a {'outcome': 'success'} record)

    For typed dataclasses, `outcome` is the dataclass field if present,
    else defaults to "success". All other dataclass fields are unpacked.
    For dicts, returns them as-is.
    """
    if isinstance(result, dict):
        return result
    if is_dataclass(result):
        d = asdict(result)
        if "outcome" not in d:
            d["outcome"] = "success"
        # Generic StepResult is also a dataclass; its payload lives in
        # the nested .data dict. Flatten it so the record has the same
        # top-level shape as typed Results (AttemptFixResult etc.) —
        # carry_forward and SQLite persistence read branch/summary at
        # top level. The dataclass's own outcome field stays
        # authoritative over any "outcome" key inside data.
        data = d.pop("data", None)
        if isinstance(data, dict):
            inner = data.pop("outcome", None)
            d.update(data)
            if inner is not None and "outcome" not in d:
                d["outcome"] = inner
        return d
    if hasattr(result, "outcome") and hasattr(result, "data"):
        # Flatten .data into the top level so generic StepResult
        # records have the same shape as typed-dataclass records
        # (which asdict flattens). Callers — carry_forward, SQLite
        # persistence — read fields like branch/summary at top
        # level; nesting them under "data" silently dropped them
        # (issue #50 RC3 test caught this). result.outcome is
        # authoritative over any "outcome" key inside data.
        merged = dict(result.data) if isinstance(result.data, dict) else {}
        merged["outcome"] = result.outcome
        return merged
    if hasattr(result, "outcome"):
        return {"outcome": result.outcome}
    return {"outcome": "unknown", "raw": repr(result)}