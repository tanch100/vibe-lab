#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PY=$(command -v python3 || command -v python)
"$PY" -m unittest discover -s tests -t . -v
# smoke test: the CLI runs end to end on the demo repo
"$PY" -m agentmd check examples/demo-repo --fail-on never > /dev/null
"$PY" -m agentmd list examples/demo-repo > /dev/null
echo "agentmd: all tests passed"
