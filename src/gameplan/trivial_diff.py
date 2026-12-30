"""trivial_diff — the Fast Classifier's trivial-diff gate, ported
from crewai-pipeline flows/ticket_flow.py (_is_trivial_diff,
thresholds at _TRIVIAL_DIFF_*).

A "trivial" diff skips the cross-vendor validator. The heuristic is
deliberately conservative: false negatives are acceptable, false
positives are not — an unnecessary review costs less than an
unreviewed bad ship. It is NOT a content-quality check; that's the
validator's job when the diff trips a threshold.
"""

from __future__ import annotations

# Centralized thresholds — tweak here, not at call sites (same
# discipline as the old system).
TRIVIAL_DIFF_MAX_LINES = 10        # + or - lines (sum)
TRIVIAL_DIFF_MAX_FILES = 1         # exactly one file
TRIVIAL_DIFF_FORBIDDEN_TOKENS = (
    # Structural changes are NOT trivial even when small. Substring
    # match is intentional: "rename " catches git's "rename from/to"
    # headers, "rename_to_new" in content signals the same flavor.
    "rename",
    "->",  # arrow rename in TS/Swift/Kotlin
    "refactor",
    "moved from", "moved to",
    "deprecated",
)


def is_trivial_diff(diff: str) -> bool:
    """True iff the diff is small enough to skip validator review.

    All three rules must pass:
      1. At most TRIVIAL_DIFF_MAX_LINES total +/- lines.
      2. Exactly TRIVIAL_DIFF_MAX_FILES file changed.
      3. No forbidden (structural-change) token anywhere.

    Primary target: typos, one-liners, missing imports, single-line
    version bumps. Empty diffs are discoveries, not trivial. A
    malformed diff (no parseable file headers) defaults to
    non-trivial so we never bypass review on garbage input.

    Note: gameplan's do_attempt_fix truncates the captured diff at
    8000 chars; a diff that long trips rule 1 anyway, so truncation
    never changes the verdict.
    """
    if not diff or not diff.strip():
        return False

    diff_lower = diff.lower()
    for tok in TRIVIAL_DIFF_FORBIDDEN_TOKENS:
        if tok in diff_lower:
            return False

    plus_minus = 0
    for line in diff.splitlines():
        if line.startswith("+"):
            plus_minus += 1
        elif line.startswith("-"):
            plus_minus += 1
    if plus_minus > TRIVIAL_DIFF_MAX_LINES:
        return False

    files = set()
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            parts = line.split()
            if len(parts) >= 4:
                b_path = parts[3]
                if b_path.startswith("b/"):
                    b_path = b_path[2:]
                files.add(b_path)
    if not files or len(files) > TRIVIAL_DIFF_MAX_FILES:
        return False

    return True
