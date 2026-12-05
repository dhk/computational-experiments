# lobster-sync: put the publishing checkout on the latest main and cd into Experiment 001.
#
# Source it, so the cd sticks in your shell:
#
#     source /home/dhk/src/ce-publish/scripts/lobster-sync.sh
#
# It stops (and changes nothing) if $D is unset, if the checkout has uncommitted
# changes to tracked files, or if the fetch fails. It never checks out main: main is
# checked out in another worktree (~/src/ce-ndc), so it detaches at origin/main.
# Override the checkout with CE_PUBLISH=/path/to/checkout.

_lobster_sync() {
    local repo="${CE_PUBLISH:-/home/dhk/src/ce-publish}"
    local exp="$repo/experiments/001-spatial-density"

    if [ -z "${D:-}" ]; then
        echo "lobster-sync: set D to your data folder first, e.g. export D=/path/to/data" >&2
        return 1
    fi
    if [ ! -d "$D" ]; then
        echo "lobster-sync: D=$D is not a folder" >&2
        return 1
    fi
    if ! git -C "$repo" rev-parse --git-dir >/dev/null 2>&1; then
        echo "lobster-sync: $repo is not a git checkout" >&2
        return 1
    fi
    if [ -n "$(git -C "$repo" status --porcelain --untracked-files=no)" ]; then
        echo "lobster-sync: $repo has uncommitted changes; commit or stash them first:" >&2
        git -C "$repo" status --short --untracked-files=no >&2
        return 1
    fi
    git -C "$repo" fetch --quiet origin || { echo "lobster-sync: git fetch failed" >&2; return 1; }
    git -C "$repo" checkout --quiet --detach origin/main || return 1
    cd "$exp" || return 1
    uv sync --quiet --extra dev --extra density || { echo "lobster-sync: uv sync failed" >&2; return 1; }
    echo "lobster-sync: $(git -C "$repo" log -1 --format='%h %s') (origin/main, detached)"
    echo "lobster-sync: in $PWD, data in $D"
}

_lobster_sync_sourced=0
if [ -n "${ZSH_EVAL_CONTEXT:-}" ]; then
    case "$ZSH_EVAL_CONTEXT" in *:file*) _lobster_sync_sourced=1 ;; esac
elif [ -n "${BASH_VERSION:-}" ] && [ "${BASH_SOURCE[0]}" != "$0" ]; then
    _lobster_sync_sourced=1
fi

if [ "$_lobster_sync_sourced" = 1 ]; then
    unset _lobster_sync_sourced
    _lobster_sync
else
    unset _lobster_sync_sourced
    echo "lobster-sync: source this file so the cd sticks:" >&2
    echo "    source ${BASH_SOURCE[0]:-$0}" >&2
    _lobster_sync
    exit $?
fi
