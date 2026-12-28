#!/usr/bin/env bash
# build-snapshot: build one weekly snapshot (ASR, then ULS) from the latest main, in the build worktree.
#
#     DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data \
#       /home/dhk/src/ce-build/experiments/001-spatial-density/scripts/build-snapshot.sh 2026-12-27
#
# Run it from the dedicated build worktree (/home/dhk/src/ce-build), never from a working or
# trial checkout: it moves its own checkout. In order it
#   1. refuses a checkout with uncommitted changes to tracked files, or one on a branch
#      (a branch is someone's work; the build worktree stays detached);
#   2. fetches and detaches at origin/main, then runs that version of this script;
#   3. checks that raw/<date> (ASR) and uls/raw/<date> (ULS) both have a manifest;
#   4. runs `uv sync --locked`, then `build <date>` and `uls-build <date>` through ce-run --heavy;
#   5. checks that both build reports record this commit, with no uncommitted changes, and
#      prints `fccasr delta <date>` and where the memory traces are.
# It never publishes, loads BigQuery or uploads anything. With --dry-run it does steps 1 to 3
# and prints the commands instead of running them.

set -euo pipefail

main() {
    local dry=0 date=""
    for arg in "$@"; do
        case "$arg" in
            --dry-run) dry=1 ;;
            -h|--help) sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; return 0 ;;
            -*) echo "build-snapshot: unknown option $arg" >&2; return 2 ;;
            *) date="$arg" ;;
        esac
    done
    if [[ ! "$date" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]]; then
        echo "build-snapshot: give the snapshot date, e.g. 2026-12-27" >&2
        return 2
    fi
    : "${DATA:?build-snapshot: set DATA to the data folder (absolute path)}"
    if [[ "$DATA" != /* || ! -d "$DATA" ]]; then
        echo "build-snapshot: DATA=$DATA is not an absolute path to a folder" >&2
        return 2
    fi

    local exp repo
    exp="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
    repo="$(git -C "$exp" rev-parse --show-toplevel)"

    if [ -z "${CE_BUILD_SYNCED:-}" ]; then
        if [ -n "$(git -C "$repo" status --porcelain --untracked-files=no)" ]; then
            echo "build-snapshot: $repo has uncommitted changes; this is not a clean build worktree:" >&2
            git -C "$repo" status --short --untracked-files=no >&2
            return 1
        fi
        if git -C "$repo" symbolic-ref -q HEAD >/dev/null; then
            echo "build-snapshot: $repo is on branch $(git -C "$repo" symbolic-ref --short HEAD);" \
                 "build only in the detached build worktree (/home/dhk/src/ce-build)" >&2
            return 1
        fi
        git -C "$repo" fetch --quiet origin
        git -C "$repo" checkout --quiet --detach origin/main
        # Run the version of this script that main has now, not the one already read.
        CE_BUILD_SYNCED=1 exec "$exp/scripts/build-snapshot.sh" "$@"
    fi

    local commit
    commit="$(git -C "$repo" rev-parse HEAD)"
    echo "build-snapshot: $(git -C "$repo" log -1 --format='%h %s') (origin/main, detached) in $repo"
    for raw in "$DATA/raw/$date" "$DATA/uls/raw/$date"; do
        if [ ! -f "$raw/manifest.json" ]; then
            echo "build-snapshot: no $raw/manifest.json; has the weekly download run for $date?" >&2
            return 1
        fi
    done

    local run="$repo/scripts/ce-run"
    local cmds=(
        "uv sync --locked --quiet --extra dev --extra density"
        "$run --heavy --note \"build $date\" -- uv run fccasr --data \"$DATA\" build $date"
        "$run --heavy --note \"uls-build $date\" -- uv run fccasr --data \"$DATA\" uls-build $date"
    )
    cd "$exp"
    if [ "$dry" = 1 ]; then
        echo "build-snapshot: dry run; would run in $exp:"
        printf '  %s\n' "${cmds[@]}"
        return 0
    fi
    free -g || true
    "$run" --running || true
    local c
    for c in "${cmds[@]}"; do
        echo "build-snapshot: $c"
        eval "$c"
    done

    python3 - "$DATA" "$date" "$commit" <<'PY'
import json, sys
from pathlib import Path
data, date, commit = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
bad = []
for report in (data / "reports" / f"{date}.json", data / "uls" / "reports" / f"{date}.json"):
    code = json.loads(report.read_text()).get("code") or {}
    if code.get("commit") != commit or code.get("dirty"):
        bad.append(f"{report}: built from {code.get('commit')} dirty={code.get('dirty')}, expected {commit}")
    memory = json.loads(report.read_text()).get("memory") or {}
    print(f"build-snapshot: {report.name} in {report.parent}: peak {memory.get('peak_rss_mb')} MB, "
          f"steps in {memory.get('steps')}")
if bad:
    sys.exit("build-snapshot: " + "; ".join(bad))
PY
    uv run fccasr --data "$DATA" delta "$date"
    echo "build-snapshot: $date built from $commit. Publish from ce-publish after scripts/release-checkout.sh $date."
}

main "$@"
