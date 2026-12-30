#!/usr/bin/env bash
# install-examples tests — exercise the sync script in an isolated
# HOME so the real ~/.gameplan is never touched.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
INSTALL_SCRIPT="${SCRIPT_DIR}/../scripts/install-examples.sh"

[[ -f "${INSTALL_SCRIPT}" ]] || { echo "FATAL: ${INSTALL_SCRIPT} not found" >&2; exit 1; }

fail() { echo "FAIL: $*" >&2; exit 1; }
pass() { echo "PASS: $*"; }

# make_fixture: create a temp repo-shaped dir (with symlinked
# profiles/ and plans/) and a temp HOME-shaped dir with empty
# .gameplan/{profiles,plans}. Prints "REPO_HOME" on stdout.
make_fixture() {
    local root h repo dst
    root="$(mktemp -d)"
    repo="$root/repo"
    h="$root/home"
    dst="$h/.gameplan"

    mkdir -p "$repo"
    ln -s "${REPO_ROOT}/profiles" "$repo/profiles"
    ln -s "${REPO_ROOT}/plans"    "$repo/plans"
    mkdir -p "$dst/profiles" "$dst/plans"

    echo "$root $repo $h"
}

cleanup() {
    if [[ -n "${FIXTURE_ROOT:-}" && -d "${FIXTURE_ROOT}" ]]; then
        rm -rf "${FIXTURE_ROOT}"
    fi
}
trap cleanup EXIT
trap 'exit 0' EXIT  # don't fail on cleanup trap

# --- Test 1: fresh home — every example is installed.
echo "Test 1: fresh home installs all examples"
read -r FIXTURE_ROOT repo home < <(make_fixture)
dst="$home/.gameplan"
GAMEPLAN_HOME="${dst}" bash "${INSTALL_SCRIPT}" > /tmp/install_test_out1 2>&1 \
    || { cat /tmp/install_test_out1; fail "script exited non-zero"; }
for f in "$repo/profiles"/*.yaml; do
    [[ -f "$f" ]] || continue
    base="$(basename "$f")"
    [[ -f "$dst/profiles/$base" ]] || fail "missing profile: $base"
done
for f in "$repo/plans"/*.yaml; do
    [[ -f "$f" ]] || continue
    base="$(basename "$f")"
    [[ -f "$dst/plans/$base" ]] || fail "missing plan: $base"
done
n_profiles="$(ls "$repo/profiles"/*.yaml | wc -l | tr -d ' ')"
n_plans="$(ls "$repo/plans"/*.yaml | wc -l | tr -d ' ')"
pass "fresh home: ${n_profiles} profiles + ${n_plans} plans installed"
rm -rf "${FIXTURE_ROOT}"; FIXTURE_ROOT=""

# --- Test 2: idempotent — second run reports already-present, no adds.
echo "Test 2: idempotent re-run"
read -r FIXTURE_ROOT repo home < <(make_fixture)
dst="$home/.gameplan"
GAMEPLAN_HOME="${dst}" bash "${INSTALL_SCRIPT}" > /dev/null 2>&1 \
    || fail "first run failed"
GAMEPLAN_HOME="${dst}" bash "${INSTALL_SCRIPT}" > /tmp/install_test_out2 2>&1 \
    || { cat /tmp/install_test_out2; fail "second run failed"; }
grep -q 'already-present' /tmp/install_test_out2 \
    || { cat /tmp/install_test_out2; fail "second run should report already-present"; }
grep -q '^+ \[profiles\]' /tmp/install_test_out2 \
    && fail "second run should not add anything"
pass "idempotent: second run shows already-present, no adds"
rm -rf "${FIXTURE_ROOT}"; FIXTURE_ROOT=""

# --- Test 3: existing-with-different-content is preserved.
echo "Test 3: existing file with different content is preserved"
read -r FIXTURE_ROOT repo home < <(make_fixture)
dst="$home/.gameplan"
first_profile="$(ls "$repo/profiles"/*.yaml | head -1 | xargs basename)"
echo "OPERATOR EDIT" > "$dst/profiles/$first_profile"
GAMEPLAN_HOME="${dst}" bash "${INSTALL_SCRIPT}" > /tmp/install_test_out3 2>&1 \
    || { cat /tmp/install_test_out3; fail "run failed"; }
grep -q "left alone" /tmp/install_test_out3 \
    || { cat /tmp/install_test_out3; fail "should report left-alone for clobber target"; }
[[ "$(cat "$dst/profiles/$first_profile")" == "OPERATOR EDIT" ]] \
    || fail "operator edit was overwritten"
pass "clobber protection: operator edit preserved"
rm -rf "${FIXTURE_ROOT}"; FIXTURE_ROOT=""

echo
echo "All install-examples tests passed."