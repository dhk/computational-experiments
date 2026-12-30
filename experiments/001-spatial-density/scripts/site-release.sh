#!/usr/bin/env bash
# site-release: build fcc-wireless.dhk.io for one built week and deploy it, in the site worktree.
#
#     DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data \
#       /home/dhk/src/ce-fcc-site-release/experiments/001-spatial-density/scripts/site-release.sh [<date>] [--dry-run] [--force]
#
# Run it from the dedicated site worktree (/home/dhk/src/ce-fcc-site-release), never from a working or trial
# checkout: it moves its own checkout. scripts/weekly-release.sh calls it each week after the build.
# In order it
#   1. refuses a checkout with uncommitted changes to tracked files, or one on a branch, then fetches,
#      detaches at origin/main and runs that version of this script;
#   2. takes <date>, or the newest week whose ASR and ULS build reports both exist;
#   3. stops (exit 0) if https://fcc-wireless.dhk.io/meta.json already shows that week, unless --force;
#   4. in a new folder under $SITE_WORK (default /home/dhk/data/fcc-site/weekly): `site-export` and
#      `render --site-links` for that ASR week and the same ULS week, `npm test` on the export (the Astro
#      build plus every page check), and `pack-site.py --map` (the map is the home page);
#   5. deploys with site/scripts/deploy-renderer.sh --execute (its own trial check on the server must
#      pass before the site switches), then checks the live meta.json shows the week.
# The heavy steps (render, the build) go through ce-run --heavy. It never loads BigQuery, uploads to
# Hugging Face or touches DNS. The deploy deploys by itself: DHK's choice on 2026-12-27.
# The host, user and key come from $DEPLOY_ENV (default ~/.config/fcc-wireless/deploy.env), which is not
# in the repo: FCC_SITE_USER=..., FCC_SITE_HOST=..., FCC_SITE_KEY=/abs/key.
# --dry-run does steps 1 to 3 and prints the commands. Older work folders are removed, keeping the two newest.

set -euo pipefail

SITE_URL="${FCC_SITE_URL:-https://fcc-wireless.dhk.io}"  # tests point it elsewhere

main() {
    local dry=0 force=0 date=""
    for arg in "$@"; do
        case "$arg" in
            --dry-run) dry=1 ;;
            --force) force=1 ;;
            -h|--help) sed -n '2,24p' "$0" | sed 's/^# \{0,1\}//'; return 0 ;;
            -*) echo "site-release: unknown option $arg" >&2; return 2 ;;
            *) date="$arg" ;;
        esac
    done
    if [ -n "$date" ] && [[ ! "$date" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]]; then
        echo "site-release: give the snapshot date as YYYY-MM-DD, e.g. 2026-12-27" >&2
        return 2
    fi
    : "${DATA:?site-release: set DATA to the data folder (absolute path)}"
    if [[ "$DATA" != /* || ! -d "$DATA" ]]; then
        echo "site-release: DATA=$DATA is not an absolute path to a folder" >&2
        return 2
    fi
    export PATH="${PATH:-/usr/bin:/bin}:$HOME/.local/bin:$HOME/.cargo/bin:/usr/local/bin"  # cron gives a bare PATH

    local exp repo
    exp="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
    repo="$(git -C "$exp" rev-parse --show-toplevel)"

    if [ -z "${CE_SITE_SYNCED:-}" ]; then
        if [ -n "$(git -C "$repo" status --porcelain --untracked-files=no)" ]; then
            echo "site-release: $repo has uncommitted changes; this is not a clean site worktree:" >&2
            git -C "$repo" status --short --untracked-files=no >&2
            return 1
        fi
        if git -C "$repo" symbolic-ref -q HEAD >/dev/null; then
            echo "site-release: $repo is on branch $(git -C "$repo" symbolic-ref --short HEAD);" \
                 "release only from the detached site worktree (/home/dhk/src/ce-fcc-site-release)" >&2
            return 1
        fi
        git -C "$repo" fetch --quiet origin
        git -C "$repo" checkout --quiet --detach origin/main
        # Run the version of this script that main has now, not the one already read.
        CE_SITE_SYNCED=1 exec "$exp/scripts/site-release.sh" "$@"
    fi

    if [ -z "$date" ]; then
        date="$(newest_built_week "$DATA")"
        [ -n "$date" ] || { echo "site-release: no week has both an ASR and a ULS build report in $DATA" >&2; return 1; }
    fi
    local r
    for r in "$DATA/reports/$date.json" "$DATA/uls/reports/$date.json"; do
        [ -f "$r" ] || { echo "site-release: no $r; build $date first (scripts/build-snapshot.sh)" >&2; return 1; }
    done

    local live
    live="$(curl -fsS --max-time 30 "$SITE_URL/meta.json" 2>/dev/null \
            | python3 -c 'import json,sys; print(json.load(sys.stdin).get("snapshot_date",""))' 2>/dev/null || true)"
    echo "site-release: $(git -C "$repo" log -1 --format='%h %s'); week $date; live site shows ${live:-nothing readable}"
    if [ "$live" = "$date" ] && [ "$force" != 1 ]; then
        echo "site-release: $SITE_URL already shows $date; nothing to do (--force to release it again)"
        return 0
    fi

    local work_root="${SITE_WORK:-/home/dhk/data/fcc-site/weekly}"
    [[ "$work_root" == /* ]] || { echo "site-release: SITE_WORK must be an absolute path" >&2; return 2; }
    local work="$work_root/$date-$(date -u +%Y%m%dT%H%M%SZ)"
    local env_file="${DEPLOY_ENV:-$HOME/.config/fcc-wireless/deploy.env}"
    local run="$repo/scripts/ce-run"
    local site="$exp/site"
    # Earlier packs, so structure pages that left the data answer 410 instead of 404 (pack-site.py
    # --previous-db; each pack's gone table carries the older ones forward). The 12-06 pack predates
    # the weekly folders. SITE_PREVIOUS_DBS (colon-separated absolute paths) adds more.
    local prev=() f
    for f in "$work_root"/*/pack/fcc-wireless-*.sqlite /home/dhk/data/fcc-site-deploy/pack/fcc-wireless-*.sqlite; do
        [ -f "$f" ] && prev+=("--previous-db \"$f\"")
    done
    if [ -n "${SITE_PREVIOUS_DBS:-}" ]; then
        local extra
        IFS=: read -r -a extra <<<"$SITE_PREVIOUS_DBS"
        for f in "${extra[@]}"; do [ -n "$f" ] && prev+=("--previous-db \"$f\""); done
    fi
    local cmds=(
        "uv sync --locked --quiet --extra dev --extra density"
        "$run --note \"site-export $date\" -- uv run fccasr --data \"$DATA\" site-export --snapshot-date $date --uls-snapshot-date $date --out \"$work/export\""
        "$run --heavy --note \"site render $date\" -- uv run fccasr --data \"$DATA\" render --snapshot-date $date --uls-snapshot-date $date --canonical $SITE_URL/ --site-links --out \"$work/map\""
        "cd \"$site\" && npm ci --no-audit --no-fund --silent"
        "$run --heavy --note \"site build $date\" -- env SITE_DATA=\"$work/export\" npm test"
        "python3 scripts/pack-site.py --dist \"$site/dist\" --out \"$work/pack\" --map \"$work/map\" ${prev[*]}"
        "check_pack \"$work/pack\" $date"
        "$run --note \"site deploy $date\" -- scripts/deploy-renderer.sh --user \"\$FCC_SITE_USER\" --host \"\$FCC_SITE_HOST\" --key \"\$FCC_SITE_KEY\" --pack \"$work/pack\" --execute"
        "check_live $date"
    )
    if [ "$dry" = 1 ]; then
        echo "site-release: dry run; would run in $exp, with the deploy settings from $env_file:"
        printf '  %s\n' "${cmds[@]}"
        return 0
    fi
    [ -f "$env_file" ] || { echo "site-release: no $env_file (FCC_SITE_USER, FCC_SITE_HOST, FCC_SITE_KEY)" >&2; return 1; }
    # shellcheck disable=SC1090
    . "$env_file"
    : "${FCC_SITE_USER:?site-release: $env_file sets no FCC_SITE_USER}" "${FCC_SITE_HOST:?site-release: $env_file sets no FCC_SITE_HOST}" "${FCC_SITE_KEY:?site-release: $env_file sets no FCC_SITE_KEY}"
    mkdir -p "$work"
    free -g || true
    "$run" --running || true
    cd "$exp"
    local c
    for c in "${cmds[@]}"; do
        echo "site-release: $c"
        eval "$c"
    done
    prune_work "$work_root"
    echo "site-release: $SITE_URL now shows $date, built from $(git -C "$repo" rev-parse --short HEAD)."
}

# The newest date with both build reports, from the report file names.
newest_built_week() {
    local d
    for d in $(ls -1 "$1/reports" 2>/dev/null | sed -n 's/^\([0-9]\{4\}-[0-9]\{2\}-[0-9]\{2\}\)\.json$/\1/p' | sort -r); do
        if [ -f "$1/uls/reports/$d.json" ]; then echo "$d"; return 0; fi
    done
}

# The pack is the week asked for, and the map is its home page.
check_pack() {
    python3 - "$1" "$2" <<'PY'
import json, sqlite3, sys
from pathlib import Path
pack, want = Path(sys.argv[1]), sys.argv[2]
dbs = list(pack.glob("fcc-wireless-*.sqlite"))
assert len(dbs) == 1, f"expected one database in {pack}, found {len(dbs)}"
info = dict(sqlite3.connect(dbs[0]).execute("select key, value from info"))
assert info["snapshot_date"] == want, f"pack is {info['snapshot_date']}, not {want}"
assert info["sample"] == "0", "pack is a sample build"
assert json.loads(info["plain_pages"]) == ["/"], "the map is not the home page"
assert (pack / "release" / "index.html").is_file() and (pack / "release" / "towers.json").is_file()
v = json.loads((pack / "release" / "version.json").read_text())
print(f"site-release: pack {want}, {info['pages']} stored pages; map {json.dumps(v)[:200]}")
PY
}

# The live site shows the week, and its home page (the map) and a stored page answer.
# The host's cache (LiteSpeed, max-age=3600) can serve the old meta.json for a while after the switch:
# on 2026-12-28 it showed the old week right after the switch and the new one a minute later. So ask
# with a query the cache has not seen, and keep asking for up to $LIVE_WAIT seconds (default 600).
check_live() {
    local got="" waited=0 wait="${LIVE_WAIT:-600}"
    while :; do
        got="$(curl -fsS --max-time 30 "$SITE_URL/meta.json?release-check=$(date +%s)" 2>/dev/null \
               | python3 -c 'import json,sys; print(json.load(sys.stdin)["snapshot_date"])' 2>/dev/null || true)"
        [ "$got" = "$1" ] && break
        if [ "$waited" -ge "$wait" ]; then
            echo "site-release: live meta.json shows ${got:-nothing readable}, not $1, after ${waited}s" >&2
            return 1
        fi
        sleep 20; waited=$((waited + 20))
    done
    echo "site-release: live meta.json shows $1 after ${waited}s"
    local p code
    for p in / /search/ /version.json /robots.txt /sitemap.xml; do
        code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 30 "$SITE_URL$p")"
        [ "$code" = 200 ] || { echo "site-release: $SITE_URL$p answers $code" >&2; return 1; }
    done
    echo "site-release: live check passed for $1"
}

# Keep the two newest work folders; each holds a 3-4 GB build. Only names this script makes are removed.
prune_work() {
    local root="$1" old
    for old in $(ls -1 "$root" | grep -E '^[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{8}T[0-9]{6}Z$' | sort -r | tail -n +3); do
        rm -rf -- "${root:?}/${old:?}"
        echo "site-release: removed old work folder $root/$old"
    done
}

main "$@"
