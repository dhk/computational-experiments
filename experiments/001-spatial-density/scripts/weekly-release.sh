#!/usr/bin/env bash
# Weekly release of fcc-wireless.dhk.io, for cron on lobster, after scripts/weekly-snapshot.sh has
# downloaded the week:
#
#   DATA=/abs/path/to/data scripts/weekly-release.sh [--dry-run]
#
# 1. Finds the newest week whose ASR and ULS downloads both have a manifest, and stops (exit 2) if
#    either download mixes files from more than one FCC build.
# 2. If that week has no build reports yet, builds it with build-snapshot.sh in the build worktree
#    ($CE_BUILD, default /home/dhk/src/ce-build), which detaches there at origin/main itself.
# 3. Releases the newest built week to fcc-wireless.dhk.io with site-release.sh in the site worktree
#    ($CE_SITE, default /home/dhk/src/ce-fcc-site-release), which stops at once if the site already shows it.
# 4. Then loads BigQuery and releases Hugging Face with dataset-release.sh (see the end of this file).
# It never changes DNS, who can read anything, or deletes raw data. Each run appends to
# $DATA/logs/weekly-release.log; a lock stops two runs overlapping. Running it again is harmless.
# --dry-run passes --dry-run to each script it runs.
set -euo pipefail

: "${DATA:?set DATA to the data root, e.g. /home/dhk/src/computational-experiments/experiments/001-spatial-density/data}"
[[ "$DATA" == /* && -d "$DATA" ]] || { echo "weekly-release: DATA=$DATA is not an absolute path to a folder" >&2; exit 2; }
export PATH="${PATH:-/usr/bin:/bin}:$HOME/.local/bin:$HOME/.cargo/bin:/usr/local/bin"  # cron gives a bare PATH
CE_BUILD="${CE_BUILD:-/home/dhk/src/ce-build}"
CE_SITE="${CE_SITE:-/home/dhk/src/ce-fcc-site-release}"
SCRIPTS=experiments/001-spatial-density/scripts
dry=()
for arg in "$@"; do
  case "$arg" in
    --dry-run) dry=(--dry-run) ;;
    *) echo "weekly-release: unknown argument $arg" >&2; exit 2 ;;
  esac
done

mkdir -p "$DATA/logs"
LOG="$DATA/logs/weekly-release.log"
exec 9>"$DATA/logs/weekly-release.lock"
if ! flock -n 9; then
  echo "$(date -u +%FT%TZ) another weekly-release run holds the lock; exiting" >>"$LOG"
  exit 0
fi
exec > >(tee -a "$LOG") 2>&1
echo "== $(date -u +%FT%TZ) weekly-release ${dry[*]:-}"

week=""
for d in $(ls -1 "$DATA/raw" 2>/dev/null | grep -E '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' | sort -r); do
  if [ -f "$DATA/raw/$d/manifest.json" ] && [ -f "$DATA/uls/raw/$d/manifest.json" ]; then week="$d"; break; fi
done
[ -n "$week" ] || { echo "weekly-release: no week has both downloads in $DATA"; exit 1; }
echo "weekly-release: newest downloaded week $week"
# A download the weekly cron flagged (files from more than one FCC build) is never built or released by
# itself: it waits for a look by hand, and the live site stays on the last good week.
EXP="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if ! (cd "$EXP" && uv run --quiet python -m fccasr.weekly --data "$DATA" --check-week "$week"); then
  echo "weekly-release: $week needs a look by hand (see above); not building or releasing it"
  exit 2
fi

if [ -f "$DATA/reports/$week.json" ] && [ -f "$DATA/uls/reports/$week.json" ]; then
  echo "weekly-release: $week is already built"
else
  echo "weekly-release: building $week in $CE_BUILD"
  DATA="$DATA" "$CE_BUILD/$SCRIPTS/build-snapshot.sh" "$week" "${dry[@]}"
  if [ "${#dry[@]}" -gt 0 ]; then
    echo "weekly-release: dry run; after the build, would release $week with $CE_SITE/$SCRIPTS/site-release.sh"
    exit 0
  fi
fi

echo "weekly-release: releasing the site from $CE_SITE"
DATA="$DATA" "$CE_SITE/$SCRIPTS/site-release.sh" "${dry[@]}"

# 4. Then the datasets, once the site is out: dataset-release.sh loads the week into BigQuery and
#    releases it on Hugging Face from the publish worktree (DHK's standing yes for the weekly load,
#    given by merging it).
CE_PUBLISH="${CE_PUBLISH:-/home/dhk/src/ce-publish}"
echo "weekly-release: releasing the datasets from $CE_PUBLISH"
DATA="$DATA" CE_PUBLISH="$CE_PUBLISH" "$CE_SITE/$SCRIPTS/dataset-release.sh" "${dry[@]}"
echo "== $(date -u +%FT%TZ) weekly-release done"
