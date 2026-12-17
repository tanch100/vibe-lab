#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PY=$(command -v python3 || command -v python)
"$PY" -m unittest discover -s tests -t . -v
# smoke test: the CLI runs end to end on the demo skills
"$PY" -m skillcheck examples/skills --fail-on never > /dev/null
"$PY" -m skillcheck match "make a chart" examples/skills > /dev/null
echo "skillcheck: all tests passed"
