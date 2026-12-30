#!/usr/bin/env bash
# dataset-release: load one built week into BigQuery and release it on Hugging Face, from the publish worktree.
#
#     DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data \
#       experiments/001-spatial-density/scripts/dataset-release.sh [<date>] [--dry-run] [--force]
#
# scripts/weekly-release.sh calls it each week after the site release. It runs from a main checkout and
# drives the publish worktree ($CE_PUBLISH, default /home/dhk/src/ce-publish), which release-checkout.sh
# puts on the exact commit that built the week, so the release runs the code that built the data.
# In order it
#   1. takes <date>, or the newest week whose ASR and ULS build reports both exist;
#   2. stops (exit 0) if $DATA/release/<date>/published.json says the week is already released, unless --force;
#   3. release-checkout.sh <date> in the publish worktree, then `fccasr release <date>` (the manifest);
#   4. stops (exit 3) if any BigQuery table the loads or the DDL would touch does not exist yet: a table's
#      first load is DHK's call, so it waits for him;
#   5. ASR: ddl --apply, bq-load (bronze, silver, gold) and describe; ULS: publish-uls.sh --include-public
#      (uls-ddl, uls-bq-load, uls-describe, the map views, the retention check); all with --execute;
#   6. release-mark (the manifest hash in the gold and silver descriptions), then
#      parity --expect-public --execute --no-hf: BigQuery against the manifest, before anything reaches Hugging Face;
#   7. hf-stage into a fresh folder, release-stage, `hf upload` to $HF_REPO (deleting data/ files the week
#      no longer has), a new tag snapshot-<date> (never moved), then parity --no-bigquery on that tag;
#   8. writes $DATA/release/<date>/published.json.
# It stops at the first failure and leaves everything as it is. It never creates datasets, changes who can
# read anything (bq-public, IAM, Hugging Face visibility), edits suppressions, or drops or retypes a column.
# Loads and parity run through ce-run (loads with --heavy). Output goes to $DATA/logs/dataset-release.log.
# The weekly load runs without asking: DHK's standing yes when he merged this script. A run by hand for any
# other week still asks him first.
# --dry-run prints the steps without running them.

set -euo pipefail

HF_REPO="${HF_REPO:-davehk/fcc-wireless-towers-and-links}"

main() {
    local dry=0 force=0 date=""
    for arg in "$@"; do
        case "$arg" in
            --dry-run) dry=1 ;;
            --force) force=1 ;;
            -h|--help) sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'; return 0 ;;
            -*) echo "dataset-release: unknown option $arg" >&2; return 2 ;;
            *) date="$arg" ;;
        esac
    done
    if [ -n "$date" ] && [[ ! "$date" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]]; then
        echo "dataset-release: give the snapshot date as YYYY-MM-DD, e.g. 2027-01-03" >&2
        return 2
    fi
    : "${DATA:?dataset-release: set DATA to the data folder (absolute path)}"
    if [[ "$DATA" != /* || ! -d "$DATA" ]]; then
        echo "dataset-release: DATA=$DATA is not an absolute path to a folder" >&2
        return 2
    fi
    export PATH="${PATH:-/usr/bin:/bin}:$HOME/.local/bin:$HOME/.cargo/bin:/usr/local/bin"  # cron gives a bare PATH
    export PYTHONWARNINGS=ignore:urllib3

    local publish="${CE_PUBLISH:-/home/dhk/src/ce-publish}"
    local pexp="$publish/experiments/001-spatial-density"
    [ -x "$pexp/scripts/release-checkout.sh" ] || { echo "dataset-release: no publish worktree at $publish" >&2; return 1; }

    if [ -z "$date" ]; then
        date="$(newest_built_week "$DATA")"
        [ -n "$date" ] || { echo "dataset-release: no week has both an ASR and a ULS build report in $DATA" >&2; return 1; }
    fi
    local r
    for r in "$DATA/reports/$date.json" "$DATA/uls/reports/$date.json"; do
        [ -f "$r" ] || { echo "dataset-release: no $r; build $date first (scripts/build-snapshot.sh)" >&2; return 1; }
    done
    local marker="$DATA/release/$date/published.json"
    if [ -f "$marker" ] && [ "$force" != 1 ]; then
        echo "dataset-release: $date is already released ($marker); nothing to do (--force to release it again)"
        return 0
    fi

    local run="$publish/scripts/ce-run"
    local stage="${HF_STAGE_ROOT:-/home/dhk/data/hf-stage}/$date-$(date -u +%Y%m%dT%H%M%SZ)"
    local manifest="$DATA/release/$date/release-manifest.json"
    local f="uv run fccasr --data \"$DATA\""
    local cmds=(
        "DATA=\"$DATA\" \"$pexp/scripts/release-checkout.sh\" $date"
        "cd \"$pexp\""
        "$f release $date"
        "check_tables $date"
        "$f ddl --apply --execute"
        "$run --heavy --note \"dataset bq-load $date\" -- $f bq-load $date --layers bronze,silver,gold --execute"
        "$f describe --layers bronze,silver,gold --execute"
        "$run --heavy --note \"dataset uls load $date\" -- env DATA=\"$DATA\" SNAPSHOT=$date ./publish-uls.sh --include-public --execute"
        "$f release-mark $date --execute"
        "$run --note \"dataset parity bigquery $date\" -- $f parity $date --expect-public --execute --no-hf"
        "$f hf-stage --out \"$stage\" --repo $HF_REPO --manifest \"$manifest\""
        "$f release-stage $date \"$stage\""
        "$run --note \"dataset hf upload $date\" -- uvx --from huggingface_hub hf upload $HF_REPO \"$stage\" . --repo-type dataset --delete \"data/**\" --commit-message \"Gold, ASR and ULS snapshot $date: weekly release\""
        "ensure_tag $date"
        "$f parity $date --no-bigquery --hf-repo $HF_REPO --hf-revision snapshot-$date"
        "mark_released $date \"$marker\" \"$publish\""
    )
    if [ "$dry" = 1 ]; then
        # The checks release-checkout.sh makes (one commit built both, clean detached worktree, tag) run for real.
        DATA="$DATA" "$pexp/scripts/release-checkout.sh" "$date" --dry-run
        echo "dataset-release: week $date; dry run; would run, from $publish:"
        printf '  %s\n' "${cmds[@]}"
        return 0
    fi
    mkdir -p "$DATA/logs"
    exec > >(tee -a "$DATA/logs/dataset-release.log") 2>&1
    echo "== $(date -u +%FT%TZ) dataset-release $date"
    local c
    for c in "${cmds[@]}"; do
        echo "dataset-release: $c"
        eval "$c"
    done
    echo "dataset-release: $date is in BigQuery and on Hugging Face (tag snapshot-$date)."
}

newest_built_week() {
    local d
    for d in $(ls -1 "$1/reports" 2>/dev/null | sed -n 's/^\([0-9]\{4\}-[0-9]\{2\}-[0-9]\{2\}\)\.json$/\1/p' | sort -r); do
        if [ -f "$1/uls/reports/$d.json" ]; then echo "$d"; return 0; fi
    done
}

# Every BigQuery table that this week's DDL and loads would touch must already exist. A missing one means a
# table's first load, which is DHK's to approve: stop with exit 3 before anything is changed.
check_tables() {
    local out
    # The DDL dry runs print only `bq query ... < file.sql`, so read the tables from the SQL files too:
    # `ddl --apply --execute` runs every statement in them, whether or not this week has a file for it.
    out="$(uv run fccasr --data "$DATA" ddl --apply; uv run fccasr --data "$DATA" uls-ddl --apply
           uv run fccasr --data "$DATA" bq-load "$1"; uv run fccasr --data "$DATA" uls-bq-load "$1"
           cat bigquery/ddl/*.sql)"
    printf '%s\n' "$out" | python3 -c '
import json, re, subprocess, sys
want = sorted(set(re.findall(r"\bfcc_wireless(?:_bronze|_silver)?\.[A-Za-z0-9_]+", sys.stdin.read())))
if not want:
    sys.exit("dataset-release: found no BigQuery tables in the dry runs")
project = sys.argv[1]
have = set()
for ds in sorted({w.split(".")[0] for w in want}):
    out = subprocess.run(["bq", "ls", "--max_results=10000", "--format=json", project + ":" + ds],
                         check=True, capture_output=True, text=True).stdout
    for t in json.loads(out or "[]"):
        have.add(ds + "." + t["tableReference"]["tableId"])
missing = [w for w in want if w not in have]
if missing:
    print("dataset-release: these tables would be created by this load: " + ", ".join(missing), file=sys.stderr)
    print("dataset-release: a first load waits for DHK; nothing was loaded", file=sys.stderr)
    sys.exit(3)
print("dataset-release: all %d tables exist" % len(want))
' "$(uv run python -c 'from fccasr.bigquery import DEFAULT_PROJECT; print(DEFAULT_PROJECT)')"
}

# Tag the upload snapshot-<date>, once. A retry after a failed parity finds the tag already there: it never
# moves it, and the parity step that follows checks the tagged files against the release instead.
ensure_tag() {
    local tag="snapshot-$1"
    if uvx --from huggingface_hub python -c '
import sys
from huggingface_hub import list_repo_refs
tags = {t.name for t in list_repo_refs(sys.argv[1], repo_type="dataset").tags}
sys.exit(0 if sys.argv[2] in tags else 1)' "$HF_REPO" "$tag"; then
        echo "dataset-release: $HF_REPO already has tag $tag; leaving it where it is and checking it"
        return 0
    fi
    uvx --from huggingface_hub hf repos tag create "$HF_REPO" "$tag" --repo-type dataset --revision main \
        -m "FCC ASR and ULS snapshot $1, weekly release"
}

mark_released() {
    python3 - "$1" "$2" "$(git -C "$3" rev-parse HEAD)" "$HF_REPO" <<'PY'
import json, sys
from datetime import datetime, timezone
date, path, commit, repo = sys.argv[1:5]
json.dump({"snapshot_date": date, "commit": commit, "hf_repo": repo, "hf_tag": f"snapshot-{date}",
           "released_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}, open(path, "w"), indent=1)
print(f"dataset-release: wrote {path}")
PY
}

main "$@"
