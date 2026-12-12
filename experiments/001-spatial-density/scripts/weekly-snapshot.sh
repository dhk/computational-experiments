#!/usr/bin/env bash
# Weekly FCC ASR and ULS download and register, for cron on lobster.
#
#   DATA=/abs/path/to/data scripts/weekly-snapshot.sh [--dry-run]
#
# Download and register only: no build, BigQuery load, publish or Hugging Face step.
# Skips a week already in $DATA/raw/<date>/ or $DATA/uls/raw/<date>/, so running it
# twice is harmless. Output is appended to $DATA/logs/weekly-snapshot.log, and the run
# goes through scripts/ce-run so it shows in the shared run log. Exit 2 means a folder
# needs a look (see the log); cron mails non-empty output only if MAILTO is set.
set -euo pipefail

: "${DATA:?set DATA to the data root, e.g. /home/dhk/src/computational-experiments/experiments/001-spatial-density/data}"
EXP="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"     # experiments/001-spatial-density
REPO="$(cd "$EXP/../.." && pwd)"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/usr/local/bin:/usr/bin:/bin:${PATH:-}"

mkdir -p "$DATA/logs"
LOG="$DATA/logs/weekly-snapshot.log"
exec 9>"$DATA/logs/weekly-snapshot.lock"
if ! flock -n 9; then
  echo "$(date -u +%FT%TZ) another weekly-snapshot run holds the lock; exiting" >>"$LOG"
  exit 0
fi

cd "$EXP"
echo "== $(date -u +%FT%TZ) weekly-snapshot $(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo '?')" >>"$LOG"
set +e
"$REPO/scripts/ce-run" --note weekly-snapshot -- \
  uv run python -m fccasr.weekly --data "$DATA" "$@" 2>&1 | tee -a "$LOG"
status=${PIPESTATUS[0]}
set -e
echo "== exit $status" >>"$LOG"
exit "$status"
