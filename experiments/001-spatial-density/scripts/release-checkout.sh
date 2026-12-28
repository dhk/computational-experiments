#!/usr/bin/env bash
# release-checkout: put the publish worktree on the exact commit a snapshot was built from.
#
#     DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data \
#       /home/dhk/src/ce-publish/experiments/001-spatial-density/scripts/release-checkout.sh 2026-12-27
#
# Publishing (BigQuery loads, describe, the map, Hugging Face) then runs from the code that
# built the data, never from whatever the worktree had checked out. It
#   1. reads the commit from both build reports, $DATA/reports/<date>.json (ASR) and
#      $DATA/uls/reports/<date>.json (ULS), and refuses if they differ, either was built
#      from uncommitted changes, or a later week has been built since (gold holds only the
#      newest build, so an older week can't be released from it);
#   2. fetches tags and, if tag snapshot-<date> exists, refuses unless it points at that commit;
#   3. refuses a checkout with uncommitted changes to tracked files, or one on a branch;
#   4. detaches at that commit and runs `uv sync --locked`.
# It never creates or moves a tag and never publishes; the release steps do that, with DHK's yes.
# With --dry-run it does the checks and prints the commit without checking it out.

set -euo pipefail

main() {
    local dry=0 date=""
    for arg in "$@"; do
        case "$arg" in
            --dry-run) dry=1 ;;
            -h|--help) sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; return 0 ;;
            -*) echo "release-checkout: unknown option $arg" >&2; return 2 ;;
            *) date="$arg" ;;
        esac
    done
    if [[ ! "$date" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]]; then
        echo "release-checkout: give the snapshot date, e.g. 2026-12-27" >&2
        return 2
    fi
    : "${DATA:?release-checkout: set DATA to the data folder (absolute path)}"

    local exp repo commit
    exp="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
    repo="$(git -C "$exp" rev-parse --show-toplevel)"
    commit="$(python3 - "$DATA" "$date" <<'PY'
import json, sys
from pathlib import Path
data, date = Path(sys.argv[1]), sys.argv[2]
commits = {}
for name, report in (("ASR", data / "reports" / f"{date}.json"), ("ULS", data / "uls" / "reports" / f"{date}.json")):
    if not report.exists():
        sys.exit(f"release-checkout: no build report {report}; build {date} first")
    code = json.loads(report.read_text()).get("code") or {}
    if not code.get("commit"):
        sys.exit(f"release-checkout: {report} records no commit")
    later = sorted(p.stem for p in report.parent.glob("????-??-??.json") if p.stem > date)
    if later:
        sys.exit(f"release-checkout: {name} has been built for {later[-1]} since {date}; gold now holds "
                 f"{later[-1]}, so release that week (or rebuild {date})")
    if code.get("dirty"):
        sys.exit(f"release-checkout: {report} was built from uncommitted changes; rebuild it with build-snapshot.sh")
    commits[name] = code["commit"]
if len(set(commits.values())) != 1:
    sys.exit("release-checkout: ASR and ULS were built from different commits: "
             + ", ".join(f"{n} {c[:7]}" for n, c in commits.items()) + "; rebuild both with build-snapshot.sh")
print(next(iter(commits.values())))
PY
)"

    git -C "$repo" fetch --quiet --tags origin
    local tag="snapshot-$date"
    if git -C "$repo" rev-parse -q --verify "refs/tags/$tag" >/dev/null; then
        local tagged
        tagged="$(git -C "$repo" rev-parse "$tag^{commit}")"
        if [ "$tagged" != "$commit" ]; then
            echo "release-checkout: tag $tag is at ${tagged:0:7}, but $date was built from ${commit:0:7}" >&2
            return 1
        fi
    fi
    if ! git -C "$repo" cat-file -e "$commit^{commit}" 2>/dev/null; then
        echo "release-checkout: commit ${commit:0:7} is not in $repo; is it pushed to origin?" >&2
        return 1
    fi
    if [ -n "$(git -C "$repo" status --porcelain --untracked-files=no)" ]; then
        echo "release-checkout: $repo has uncommitted changes:" >&2
        git -C "$repo" status --short --untracked-files=no >&2
        return 1
    fi
    if git -C "$repo" symbolic-ref -q HEAD >/dev/null; then
        echo "release-checkout: $repo is on branch $(git -C "$repo" symbolic-ref --short HEAD);" \
             "publish only from the detached publish worktree (/home/dhk/src/ce-publish)" >&2
        return 1
    fi
    if [ "$dry" = 1 ]; then
        echo "release-checkout: dry run; would detach $repo at ${commit:0:7} (built $date)"
        return 0
    fi
    git -C "$repo" checkout --quiet --detach "$commit"
    (cd "$exp" && uv sync --locked --quiet --extra dev --extra density)
    echo "release-checkout: $repo at $(git -C "$repo" log -1 --format='%h %s'), the commit that built $date"
}

main "$@"
