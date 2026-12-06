#!/usr/bin/env bash
set -euo pipefail
# Runs from the experiment folder this script sits in. Override DATA or SNAPSHOT
# in the environment, e.g. DATA=/path/to/data ./publish-uls.sh --execute
EXP="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${DATA:-$EXP/data}"
SNAPSHOT="${SNAPSHOT:-2026-11-29}"
EXECUTE=""; LAYERS=bronze
for arg in "$@"; do
  case "$arg" in
    --execute) EXECUTE=--execute ;;
    --include-public) LAYERS=bronze,silver,gold ;;
    *) echo "usage: $0 [--execute] [--include-public]" >&2; exit 2 ;;
  esac
done
export PYTHONWARNINGS=ignore:urllib3
cd "$EXP"
f() { uv run fccasr --data "$DATA" "$@"; }
f uls-ddl --apply $EXECUTE
f uls-bq-load "$SNAPSHOT" --layers "$LAYERS" $EXECUTE
f uls-describe --layers "$LAYERS" $EXECUTE
if [[ "$LAYERS" == bronze ]]; then f views $EXECUTE; else f views --beams $EXECUTE; fi
# Fail the release if any table, partition or dataset default would expire (issue #60).
if [[ -n "$EXECUTE" ]]; then f retention --check; fi
