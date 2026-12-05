#!/usr/bin/env bash
set -euo pipefail
SNAPSHOT=2026-11-29
DATA=~/src/computational-experiments/experiments/001-spatial-density/data
EXP=~/src/ce-publish/experiments/001-spatial-density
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
