#!/usr/bin/env bash
# install-examples.sh — sync the repo's example profiles and plans
# into the operator's runtime directories (~/.gameplan/profiles/ and
# ~/.gameplan/plans/). Non-destructive: existing files are NOT
# overwritten. Operator edits survive.
#
# Idempotent: safe to run repeatedly. Prints a per-file diff:
#   + added       file did not exist in destination
#   = present     already there, no action
#   ! would-clobber  file exists with different content; left alone
#
# Usage:
#   ./scripts/install-examples.sh                 # from repo root
#   GAMEPLAN_HOME=/custom/path ./scripts/install-examples.sh
#
# Exit codes:
#   0  success (including partial: some files skipped as would-clobber)
#   1  source dirs missing
#   2  destination dirs unwritable

set -euo pipefail

# Resolve repo root from this script's location.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

GAMEPLAN_HOME="${GAMEPLAN_HOME:-${HOME}/.gameplan}"
PROFILES_SRC="${REPO_ROOT}/profiles"
PLANS_SRC="${REPO_ROOT}/plans"
PROFILES_DST="${GAMEPLAN_HOME}/profiles"
PLANS_DST="${GAMEPLAN_HOME}/plans"

if [[ ! -d "${PROFILES_SRC}" ]]; then
    echo "ERROR: source profiles dir not found: ${PROFILES_SRC}" >&2
    exit 1
fi
if [[ ! -d "${PLANS_SRC}" ]]; then
    echo "ERROR: source plans dir not found: ${PLANS_SRC}" >&2
    exit 1
fi

# Create destination dirs if missing. mkdir -p is fine even when
# they already exist.
if ! mkdir -p "${PROFILES_DST}" 2>/dev/null; then
    echo "ERROR: cannot create profiles dir: ${PROFILES_DST}" >&2
    exit 2
fi
if ! mkdir -p "${PLANS_DST}" 2>/dev/null; then
    echo "ERROR: cannot create plans dir: ${PLANS_DST}" >&2
    exit 2
fi

# sync_dir <src_dir> <dst_dir> <label>
# Walks every *.yaml in src_dir (basename only, no recursion) and
# copies it to dst_dir/<basename> if absent or identical.
# Prints one line per file with a status marker.
sync_dir() {
    local src="$1" dst="$2" label="$3"
    local added=0 present=0 clobber=0 total=0

    # Iterate deterministically — sorted order so the diff is
    # reproducible across runs.
    local f
    for f in "$src"/*.yaml; do
        [[ -f "$f" ]] || continue
        total=$((total + 1))
        local base
        base="$(basename "$f")"
        local target="${dst}/${base}"

        if [[ ! -e "${target}" ]]; then
            cp "$f" "${target}"
            echo "  + [${label}] ${base}"
            added=$((added + 1))
        elif cmp -s "$f" "${target}"; then
            echo "  = [${label}] ${base}"
            present=$((present + 1))
        else
            echo "  ! [${label}] ${base}  (exists with different content; left alone)"
            clobber=$((clobber + 1))
        fi
    done

    echo "  -- ${label}: ${added} added, ${present} already-present, ${clobber} left-alone-of-${total}"
}

echo "Syncing example profiles and plans into ${GAMEPLAN_HOME}"
echo "  source profiles: ${PROFILES_SRC}"
echo "  source plans:    ${PLANS_SRC}"
echo

sync_dir "${PROFILES_SRC}" "${PROFILES_DST}" "profiles"
echo
sync_dir "${PLANS_SRC}" "${PLANS_DST}" "plans"

echo
echo "Done."
echo "  profiles: ${PROFILES_DST}"
echo "  plans:    ${PLANS_DST}"