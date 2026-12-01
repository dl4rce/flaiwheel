#!/usr/bin/env bash
# Build and test a committed production snapshot, never the dirty checkout.
set -euo pipefail
export GIT_PAGER=cat PAGER=cat

usage() {
    cat <<'HELP'
Usage: scripts/test-local-service.sh [--ref COMMIT] local|knowledge|sharing|facts|usability|all

Defaults to HEAD. Only committed files are used, including the test suites.
Commit feature changes first, or select an existing commit with --ref.
Builds flaiwheel:e2e-<shortsha> with the committed production Dockerfile.
Uses PYTHON (one executable path/name), or the checkout's .venv/bin/python.
Requires Docker and the existing Python test dependencies; installs nothing.
Scratch files stay under the repository and are removed on exit. Docker image
cache is retained; the suites own and clean up their containers and volumes.
The selected suites explicitly opt into real Docker/model-download E2E tests.
HELP
}
fail() { printf 'Error: %s\n' "$*" >&2; exit 2; }

ref=HEAD
suite=
while [ "$#" -gt 0 ]; do
    case "$1" in
        -h|--help) usage; exit 0 ;;
        --ref)
            [ "$#" -ge 2 ] && [ -n "$2" ] || fail '--ref requires a commit/ref'
            ref=$2
            shift 2
            ;;
        local|knowledge|sharing|facts|usability|all)
            [ -z "$suite" ] || fail 'choose exactly one suite'
            suite=$1
            shift
            ;;
        *) fail "unknown selector/option: $1 (use --help)" ;;
    esac
done
[ -n "$suite" ] || fail 'choose local|knowledge|sharing|facts|usability|all (use --help)'

root=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
commit=$(git -C "$root" rev-parse --verify --end-of-options "${ref}^{commit}") ||
    fail "cannot resolve '$ref' to a commit; commit changes before testing"
shortsha=$(git -C "$root" rev-parse --short=12 "$commit")
image="flaiwheel:e2e-$shortsha"

tests=()
case "$suite" in
    local|all) tests+=(tests/integration/test_local_service.py) ;;
esac
case "$suite" in
    knowledge|all) tests+=(tests/integration/test_knowledge_e2e.py) ;;
esac
case "$suite" in
    sharing|all) tests+=(tests/integration/test_bugfix_sharing_e2e.py) ;;
esac
case "$suite" in
    facts|all) tests+=(tests/integration/test_facts_e2e.py) ;;
esac
case "$suite" in
    usability|all) tests+=(tests/integration/test_usability_e2e.py) ;;
esac
for path in tests/integration/local_service.py "${tests[@]}"; do
    git -C "$root" cat-file -e "$commit:$path" 2>/dev/null ||
        fail "$path is absent from commit $shortsha; commit the harness/suite or choose --ref with it (uncommitted tests are never used)"
done

python=${PYTHON:-$root/.venv/bin/python}
python=$(command -v "$python") || fail 'set PYTHON to an existing interpreter, or provide .venv/bin/python'
case "$python" in
    /*) ;;
    *) python="$(pwd)/$python" ;;
esac
"$python" -c 'import pytest' || fail 'pytest is missing from the selected interpreter; use an existing test environment via PYTHON'
command -v docker >/dev/null || fail 'Docker is required; install/start it before running this suite'

# Atomic mkdir refuses collisions; never reuse an existing scratch directory.
scratch="$root/.test-local-service-$$-$RANDOM"
(umask 077; mkdir "$scratch") || fail 'cannot create private repository-local scratch directory'
cleanup() {
    status=$?
    trap - EXIT
    rm -rf -- "$scratch"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
mkdir "$scratch/source" "$scratch/context" "$scratch/runtime"
export TMPDIR="$scratch/runtime"

# Tests get the complete committed tree. Docker gets only production inputs.
git -C "$root" archive --format=tar "$commit" | tar -xf - -C "$scratch/source"
inputs=(Dockerfile pyproject.toml README.md security-constraints.txt src scripts)
if git -C "$root" cat-file -e "$commit:.dockerignore" 2>/dev/null; then
    inputs+=(.dockerignore)
fi
git -C "$root" archive --format=tar "$commit" -- "${inputs[@]}" |
    tar -xf - -C "$scratch/context"
for path in Dockerfile pyproject.toml README.md security-constraints.txt src scripts; do
    [ -e "$scratch/context/$path" ] || fail "production input $path is missing from commit $shortsha"
done

printf 'Testing commit %s with image %s (suite: %s)\n' "$commit" "$image" "$suite"
docker build --tag "$image" "$scratch/context"

# Replace inherited opt-ins so unrelated suites cannot start accidentally.
export FLAIWHEEL_E2E_IMAGE="$image" FLAIWHEEL_LOCAL_E2E=1
export FLAIWHEEL_KNOWLEDGE_E2E=0 FLAIWHEEL_SHARING_E2E=0 FLAIWHEEL_FACTS_E2E=0 FLAIWHEEL_USABILITY_E2E=0
export FLAIWHEEL_GITLAB_E2E=0 FLAIWHEEL_GITLAB_INTEGRATION=0
case "$suite" in knowledge|all) export FLAIWHEEL_KNOWLEDGE_E2E=1 ;; esac
case "$suite" in sharing|all) export FLAIWHEEL_SHARING_E2E=1 ;; esac
case "$suite" in facts|all) export FLAIWHEEL_FACTS_E2E=1 ;; esac
case "$suite" in usability|all) export FLAIWHEEL_USABILITY_E2E=1 ;; esac
cd "$scratch/source"
PYTHONPATH="$scratch/source/src" "$python" -m pytest -q -s \
    --basetemp="$scratch/pytest-tmp" -o cache_dir="$scratch/pytest-cache" \
    "${tests[@]}"
