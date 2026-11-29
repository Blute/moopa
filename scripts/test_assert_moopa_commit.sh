#!/usr/bin/env bash
#
# Regression harness for scripts/assert-moopa-commit.py, the check that a project's code/moopa-commit.txt names the
# commit its code/moopa is at. Builds a throwaway project whose code/moopa is a git repository with one commit.
#
# Run from Moopa's root:
#   bash scripts/test_assert_moopa_commit.sh

set -euo pipefail

check="$PWD/scripts/assert-moopa-commit.py"
tmpdir="$(mktemp -d)"
trap 'rm -rf "$tmpdir"' EXIT
failures=0

expect() {
  local outcome="$1" label="$2" fragment="${3:-}"
  if python3 "$check" "$tmpdir/code" > "$tmpdir/out" 2>&1; then actual="pass"; else actual="refuse"; fi
  if [ "$actual" != "$outcome" ] || { [ -n "$fragment" ] && ! grep -qF -- "$fragment" "$tmpdir/out"; }; then
    echo "FAIL: $label (wanted $outcome${fragment:+ saying \"$fragment\"}, got $actual):"; sed 's/^/  /' "$tmpdir/out"
    failures=$((failures + 1))
  else
    echo "ok: $label"
  fi
}

mkdir -p "$tmpdir/code/moopa"
git -C "$tmpdir/code/moopa" init -q
git -C "$tmpdir/code/moopa" -c user.name=test -c user.email=test@example.com commit -q --allow-empty -m one
commit=$(git -C "$tmpdir/code/moopa" rev-parse HEAD)

expect refuse "a project without code/moopa-commit.txt" "is missing"
echo "$commit" > "$tmpdir/code/moopa-commit.txt"
expect pass "code/moopa-commit.txt naming code/moopa's commit" "matches"
git -C "$tmpdir/code/moopa" -c user.name=test -c user.email=test@example.com commit -q --allow-empty -m two
expect refuse "code/moopa moved without a sync" "but code/moopa is at"
rm -rf "$tmpdir/code/moopa/.git"
expect refuse "code/moopa that isn't a checkout" "is not a git checkout"
# The project is a repository and code/moopa is an empty folder in it: git would answer with the project's commit.
git -C "$tmpdir" init -q
git -C "$tmpdir" -c user.name=test -c user.email=test@example.com commit -q --allow-empty -m project
git -C "$tmpdir" rev-parse HEAD > "$tmpdir/code/moopa-commit.txt"
expect refuse "an empty code/moopa inside the project's repository" "is not a git checkout"

[ "$failures" -eq 0 ] || { echo "$failures failure(s)"; exit 1; }
echo "assert-moopa-commit.py holds."
