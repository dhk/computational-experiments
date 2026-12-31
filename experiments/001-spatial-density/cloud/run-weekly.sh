#!/usr/bin/env bash
# The weekly FCC ASR and ULS release, end to end, for the Cloud Run job fcc-weekly.
# Design: docs/design/001-cloud-run-pipeline.md.
#
#   run-weekly.sh            dry run: download, build, check and write the release manifest,
#                            then print every BigQuery and Hugging Face step without running it
#   run-weekly.sh --execute  the same, then load BigQuery, upload and tag Hugging Face, check parity
#
# Environment:
#   RUN_MODE    execute (same as --execute) or dry-run (default). The job sets it, so going live
#               is one env change and a dry run is one override, with no container arguments.
#   DATA        data root (default /work/data, the job's ephemeral disk)
#   STATE       gs:// prefix that holds DATA between runs, e.g. gs://ce-fcc-data-backup/001/data.
#               Unset: no sync, DATA itself is the state (for a local test).
#   STAGE_ROOT  where Hugging Face staging folders go (default /work/hf-stage)
#   HF_REPO     default davehk/fcc-wireless-towers-and-links
#   HF_TOKEN    Hugging Face write token, from Secret Manager (only --execute needs it)
#   MAX_ROW_CHANGE  largest share a gold or cumulative silver table may move in a week (default 0.05)
#
# It stops, before anything public changes, on: a weekly download that needs a look (exit 2),
# sanity.py STOP, contact_scan.py --strict STOP, rowcount_guard.py STOP, or a local parity failure.
# After the BigQuery load, parity against BigQuery has to pass before Hugging Face is touched, and
# parity against Hugging Face has to pass before the snapshot tag is created.
#
# A week already published (release/<date>/published.json) exits 0 at once, so the Monday retry
# schedule is harmless. Builds and loads are safe to rerun: SCD2 merges skip a merged snapshot and
# loads replace the snapshot's partition. The map (gh-pages) is not published here; see the design note.
set -euo pipefail

case "${RUN_MODE:-dry-run}" in
  execute) EXECUTE=--execute ;;
  dry-run) EXECUTE="" ;;
  *) echo "RUN_MODE must be execute or dry-run, not ${RUN_MODE}" >&2; exit 2 ;;
esac
for arg in "$@"; do
  case "$arg" in
    --execute) EXECUTE=--execute ;;
    *) echo "usage: $0 [--execute]" >&2; exit 2 ;;
  esac
done

EXP="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"   # experiments/001-spatial-density
DATA="${DATA:-/work/data}"
STAGE_ROOT="${STAGE_ROOT:-/work/hf-stage}"
HF_REPO="${HF_REPO:-davehk/fcc-wireless-towers-and-links}"
MAX_ROW_CHANGE="${MAX_ROW_CHANGE:-0.05}"
STATE="${STATE:-}"
# Never pulled from STATE: last weeks' FCC zips (only their manifests, so the weekly download
# knows the week is done), DuckDB's spill folder, and the rendered map, which lobster publishes.
PULL_EXCLUDE='^(uls/)?raw/.*\.zip$|(^|/)\.duckdb_tmp/|^(site|pages)/'
PUSH_EXCLUDE='(^|/)\.duckdb_tmp/|^(site|pages)/'
export PYTHONWARNINGS=ignore:urllib3

log() { echo "== $(date -u +%FT%TZ) $*"; }
f() { uv run fccasr --data "$DATA" "$@"; }
# A step that changes a public destination outside fccasr: printed on a dry run, run with --execute.
pub() { if [[ -n "$EXECUTE" ]]; then echo "+ $*"; "$@"; else echo "(dry run) $*"; fi; }
latest() { # newest <date>/ under $1 that has a manifest.json
  local d best=""
  for d in "$1"/*/; do
    if [[ -f "$d/manifest.json" ]]; then best="$(basename "$d")"; fi
  done
  echo "$best"
}

push_state() {
  local status=$?
  if [[ -n "$STATE" && -n "$EXECUTE" ]]; then
    log "saving $DATA to $STATE (exit $status so far)"
    gcloud storage rsync --recursive --exclude="$PUSH_EXCLUDE" "$DATA" "$STATE" || status=1
  fi
  log "exit $status"
  exit "$status"
}

cd "$EXP"
log "fcc-weekly $(git -C "$EXP" rev-parse --short HEAD 2>/dev/null || echo '?') ${EXECUTE:-dry run}"
echo "cpus $(nproc), memory $(free -g | awk '/^Mem:/ {print $2}') GiB"
mkdir -p "$DATA" "$STAGE_ROOT"
df -h "$DATA" | tail -1

if [[ -n "$STATE" ]]; then
  log "restoring $STATE to $DATA"
  gcloud storage rsync --recursive --exclude="$PULL_EXCLUDE" "$STATE" "$DATA"
fi
trap push_state EXIT

log "weekly download (skips a week already in raw/)"
uv run python -m fccasr.weekly --data "$DATA"

ASR="$(latest "$DATA/raw")"; ULS="$(latest "$DATA/uls/raw")"
[[ -n "$ASR" && -n "$ULS" ]] || { echo "no ASR or ULS snapshot under $DATA" >&2; exit 1; }
REL="$DATA/release/$ASR"
log "snapshot: ASR $ASR, ULS $ULS"
if [[ -f "$REL/published.json" ]]; then
  log "release $ASR is already published; nothing to do"
  exit 0
fi

if [[ -f "$REL/release-manifest.json" ]]; then
  log "release manifest for $ASR exists; skipping the builds (rerun after a failed publish)"
else
  log "build ASR $ASR"; f build "$ASR" >/dev/null
  log "build ULS $ULS"; f uls-build "$ULS" >/dev/null
fi

log "checks (counts only, never values)"
uv run python checks/sanity.py --data "$DATA"
uv run python scripts/uls_flag_counts.py "$DATA"
uv run python checks/contact_scan.py --data "$DATA" --strict --allow checks/contact_scan_allow.tsv

if [[ ! -f "$REL/release-manifest.json" ]]; then
  log "release manifest"; f release "$ASR" --uls-snapshot "$ULS"
fi
f parity "$ASR" --no-bigquery --no-hf
PREV=""
for d in "$DATA"/release/*/; do
  b="$(basename "$d")"
  if [[ "$b" < "$ASR" && -f "$d/release-manifest.json" ]]; then PREV="${d%/}/release-manifest.json"; fi
done
log "row counts against the previous release ${PREV:+($PREV)}"
uv run python checks/rowcount_guard.py "$REL/release-manifest.json" ${PREV:+"$PREV"} --max-change "$MAX_ROW_CHANGE"

BQ_BEFORE="$(date -u +%FT%TZ)"  # undo point for time travel (design note, "Undoing a bad week")
log "BigQuery: expirations, datasets, tables, loads, descriptions, views; undo point $BQ_BEFORE"
f retention
f datasets $EXECUTE
f ddl --apply $EXECUTE
f bq-load "$ASR" --layers bronze,silver,gold $EXECUTE
f describe --layers bronze,silver,gold $EXECUTE
DATA="$DATA" SNAPSHOT="$ULS" ./publish-uls.sh --include-public $EXECUTE
f release-mark "$ASR" $EXECUTE
if [[ -n "$EXECUTE" ]]; then
  f parity "$ASR" --expect-public --execute --no-hf
fi

log "Hugging Face: stage, check against the manifest, upload, parity, tag"
STAGE="$STAGE_ROOT/$ASR-$(date -u +%Y%m%dT%H%M%SZ)"
f hf-stage --out "$STAGE" --repo "$HF_REPO" --manifest "$REL/release-manifest.json"
f release-stage "$ASR" "$STAGE"
pub uvx --from huggingface_hub hf upload "$HF_REPO" "$STAGE" . --repo-type dataset \
  --delete "data/**" --commit-message "Gold, ASR snapshot $ASR and ULS snapshot $ULS: weekly release"
if [[ -n "$EXECUTE" ]]; then
  f parity "$ASR" --expect-public --execute
fi
# The repo is public: a published tag is never moved (runbook step 15), so an existing one stops here.
pub uvx --from huggingface_hub hf repos tag create "$HF_REPO" "snapshot-$ASR" --repo-type dataset \
  --revision main -m "FCC ASR snapshot $ASR and ULS snapshot $ULS, weekly release"
if [[ -n "$EXECUTE" ]]; then
  f parity "$ASR" --expect-public --execute --hf-revision "snapshot-$ASR"
  printf '{"asr": "%s", "uls": "%s", "manifest_sha256": "%s", "bigquery_before": "%s", "published_at": "%s", "by": "fcc-weekly %s"}\n' \
    "$ASR" "$ULS" "$(sha256sum "$REL/release-manifest.json" | cut -d' ' -f1)" "$BQ_BEFORE" "$(date -u +%FT%TZ)" \
    "$(git -C "$EXP" rev-parse --short HEAD 2>/dev/null || echo '?')" >"$REL/published.json"
  log "published release $ASR; the map is not republished here (lobster: fccasr publish)"
else
  log "dry run finished; nothing was loaded, uploaded, tagged or saved to $STATE"
fi
