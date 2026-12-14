#!/usr/bin/env bash
# Runs every project's test.sh. Exits non-zero if any project fails.
set -u
cd "$(dirname "$0")/.."
fail=0; ran=0
for t in projects/*/test.sh; do
  [ -e "$t" ] || continue
  dir=$(dirname "$t"); ran=$((ran+1))
  echo "::group::$dir"
  if (cd "$dir" && bash test.sh); then echo "PASS $dir"; else echo "FAIL $dir"; fail=1; fi
  echo "::endgroup::"
done
echo "$ran project(s) tested"
exit $fail
