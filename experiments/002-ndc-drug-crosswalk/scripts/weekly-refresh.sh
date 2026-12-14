#!/usr/bin/env bash
# Weekly refresh of the NDC crosswalk, for cron on lobster.
#
#   DATA=/abs/path/to/data scripts/weekly-refresh.sh [--dry-run] [--no-build] [--publish]
#
# Asks each source whether it changed, downloads only what did into $DATA/raw/<today>/,
# builds that snapshot and compares it with the last one. It stops before BigQuery unless
# --publish is given (see docs/weekly-refresh.md). The whole run holds the shared heavy
# lock through scripts/ce-run, so it waits for any other build on lobster. Output is
# appended to $DATA/logs/weekly-refresh.log; the last result is in
# $DATA/logs/weekly-refresh.last.json. Exit 2 means something needs a look.
set -euo pipefail

: "${DATA:?set DATA to the data root, e.g. /home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk/data}"
EXP="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"     # experiments/002-ndc-drug-crosswalk
REPO="$(cd "$EXP/../.." && pwd)"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/usr/local/bin:/usr/bin:/bin:${PATH:-}"

mkdir -p "$DATA/logs"
LOG="$DATA/logs/weekly-refresh.log"
exec 9>"$DATA/logs/weekly-refresh.lock"
if ! flock -n 9; then
  echo "$(date -u +%FT%TZ) another weekly-refresh run holds the lock; exiting" >>"$LOG"
  exit 0
fi

heavy=(--heavy)
for a in "$@"; do [ "$a" = "--dry-run" ] && heavy=(); done   # a dry run only asks for dates

cd "$EXP"
echo "== $(date -u +%FT%TZ) weekly-refresh $(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo '?') $*" >>"$LOG"
set +e
"$REPO/scripts/ce-run" "${heavy[@]}" --note weekly-refresh -- \
  uv run python -m ndcx.weekly --data "$DATA" "$@" 2>&1 | tee -a "$LOG"
status=${PIPESTATUS[0]}
set -e
echo "== exit $status" >>"$LOG"
exit "$status"
