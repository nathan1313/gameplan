"""verdict — the VERDICT: VERIFIED|REJECTED contract.

Ported from crewai-pipeline flows/hermes_agent.py::_extract_verdict.
A verdict is the reviewer's final judgment on a piece of work:

  VERIFIED  — the work holds up
  REJECTED  — concrete problem found (the reasoning is in the body)
  UNKNOWN   — parse miss. NEVER treated as a verdict; the caller
              falls back to its generic outcome path. (The old
              prior incident: credential failures
              parsed as verdict-misses and a fallback model
              silently shipped VERIFIED for 12+ issues. UNKNOWN
              must stay loud.)

Consumers:
- do_validate_fix: a VERDICT line wins over the generic OUTCOME
  parse — it's the validator-specific contract.
- the hive manager: the FINAL answer's verdict decides the hive
  outcome (VERIFIED → fixed, REJECTED → cannot-fix).
"""

from __future__ import annotations

import re

VERIFIED = "VERIFIED"
REJECTED = "REJECTED"
UNKNOWN = "UNKNOWN"

# Strict: the canonical contract (uppercase label, exact value).
# Lenient: k3/M3 sometimes drift to "Verdict: VERIFIED" when
# reasoning out loud (old-system comment, prior incident —
# parser brittleness must not compound model drift).


def _patterns(values: tuple[str, ...]) -> tuple[re.Pattern[str], re.Pattern[str]]:
    vals = "|".join(values)
    return (
        re.compile(rf"VERDICT:\s*({vals})"),
        re.compile(rf"(?i)\bverdict\s*:\s*({vals})\b"),
    )


def extract_verdict(
    output: str,
    values: tuple[str, ...] = ("VERIFIED", "REJECTED"),
) -> str:
    """Extract VERDICT: <value>. Two passes, LAST match wins.

    `values` is the accepted vocabulary — VERIFIED/REJECTED for
    reviewers, TRIVIAL/SIGNIFICANT for the change classifier.
    Returns UNKNOWN when nothing matches.

    Last-match: models quote other agents' verdict lines when
    reasoning (gameplan run a3cb7034: a validator cited
    `OUTCOME: fixed` mid-REASON after its own rejected line). The
    last verdict-shaped line is the model's own final word.
    """
    strict_re, lenient_re = _patterns(values)
    strict = strict_re.findall(output)
    if strict:
        return strict[-1]
    lenient = lenient_re.findall(output)
    if lenient:
        return lenient[-1].upper()
    return UNKNOWN


def verdict_to_outcome(verdict: str, *, verified: str, rejected: str, unknown: str) -> str:
    """Map a verdict onto a caller's outcome vocabulary.

    verified/rejected/unknown are the outcomes to return for each
    case — the validator maps to verified/rejected/<generic parse>,
    the hive to fixed/cannot-fix/<manager turn outcome>.
    """
    if verdict == VERIFIED:
        return verified
    if verdict == REJECTED:
        return rejected
    return unknown
