#!/usr/bin/env bash
# Deploy the renderer: one snapshot database plus a handful of files, instead of a folder per page.
#
# Layout on the host (cPanel document root for fcc-wireless.dhk.io is ~/fcc-wireless.dhk.io/current):
#   ~/fcc-wireless.dhk.io/db/fcc-wireless-<snapshot>.<release>.sqlite   one database per release, never overwritten
#   ~/fcc-wireless.dhk.io/releases/<release>/              index.php, app/, .htaccess, stylesheet, large downloads
#   ~/fcc-wireless.dhk.io/releases/<release>/db.sqlite -> ../../db/fcc-wireless-<snapshot>.<release>.sqlite
#   ~/fcc-wireless.dhk.io/current -> releases/<release>    what the web server serves: the one live pointer
#   ~/fcc-wireless.dhk.io/db/current.sqlite                 only for releases made before db.sqlite; never changed
# Each release is pinned to the database it was checked against, so going live (or back) is one
# rename of `current` and code, assets and data always change together.
#
# Order: take the deploy lock (one deploy at a time), reserve a new release folder (stop if it
# exists), upload the database under a name no earlier run used, upload the release and link it to
# that database, check the file count, then a trial: the server's own PHP renders every address of
# the new release through its own db.sqlite link and each result must match the build
# (expected.tsv). Only then is `current` switched, in one rename. The run prints the command that
# switches back.
#
# Keeping: the live release, the one it replaced, every static release (no app/), and the newest
# --keep renderer releases (default 3) stay; older renderer releases are removed together with their
# databases. A database is removed only when no kept release links to it and db/current.sqlite
# does not point to it, so every kept release can still be switched back to.
#
# Dry run by default.
#   scripts/deploy-renderer.sh --user CPANEL_USER --host HOST --key /abs/KEY --pack /abs/pack [--php PHP] [--keep N] [--execute]
# --pack is the --out folder of scripts/pack-site.py. --php names the server's PHP command line
# binary if `php` there is not the one the web server uses.
set -euo pipefail

user="" host="" key="" pack="" base="fcc-wireless.dhk.io" php="php" keep=3 execute=0 release="$(date -u +%Y%m%dT%H%M%SZ)"
while [ $# -gt 0 ]; do
  case "$1" in
    --user) user="$2"; shift 2 ;;
    --host) host="$2"; shift 2 ;;
    --key) key="$2"; shift 2 ;;
    --pack) pack="$2"; shift 2 ;;
    --base) base="$2"; shift 2 ;;
    --php) php="$2"; shift 2 ;;
    --release) release="$2"; shift 2 ;;
    --keep) keep="$2"; shift 2 ;;
    --execute) execute=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
[ -n "$user" ] && [ -n "$host" ] && [ -n "$pack" ] || { echo "need --user, --host and --pack" >&2; exit 2; }
case "$pack" in /*) ;; *) echo "--pack must be an absolute path" >&2; exit 2 ;; esac
case "$release" in *[!A-Za-z0-9T._-]*|""|.*) echo "bad --release (letters, digits, T . _ -; not starting with a dot)" >&2; exit 2 ;; esac
case "$base" in *[!A-Za-z0-9._-]*|""|.*) echo "bad --base" >&2; exit 2 ;; esac
case "$keep" in ""|*[!0-9]*) echo "bad --keep (a whole number)" >&2; exit 2 ;; esac
case "$php" in *[!A-Za-z0-9/._-]*|"") echo "bad --php" >&2; exit 2 ;; esac
shopt -s nullglob
dbs=("$pack"/fcc-wireless-*.sqlite)
[ "${#dbs[@]}" -eq 1 ] || { echo "$pack should hold exactly one fcc-wireless-<snapshot>.sqlite" >&2; exit 2; }
db="${dbs[0]}"; dbname="$(basename "$db" .sqlite).$release.sqlite"
[ -f "$pack/release/index.php" ] && [ -f "$pack/release/app/renderer.php" ] && [ -s "$pack/expected.tsv" ] || { echo "$pack does not look like a pack" >&2; exit 2; }

ssh_opts=(-p 21098)
if [ -n "$key" ]; then
  [ -f "$key" ] || { echo "no key file at $key" >&2; exit 2; }
  ssh_opts+=(-i "$key" -o IdentitiesOnly=yes)
fi
ssh_cmd=(ssh "${ssh_opts[@]}" "$user@$host")
rsync_ssh="ssh ${ssh_opts[*]}"
target="$base/releases/$release"
files=$(find "$pack/release" -type f | wc -l)
addresses=$(wc -l < "$pack/expected.tsv")
echo "release:  $release ($files files) + $dbname ($(du -h "$db" | cut -f1), $addresses addresses)"
echo "target:   $user@$host:~/$target, served from ~/$base/current"

if [ "$execute" -ne 1 ]; then
  echo "DRY RUN. Would run:"
  echo "  ssh: take the lock ~/$base/.deploy-lock (stop if another deploy holds it)"
  echo "  ssh: mkdir -p $base/releases $base/db; stop unless ~/$base/current is a symlink"
  echo "  ssh: mkdir ~/$target; stop if it already exists"
  echo "  rsync $(basename "$db") to ~/$base/db/$dbname; stop if that name exists"
  echo "  rsync release/ to ~/$target/ (folders 755, files 644), link $target/db.sqlite -> ../../db/$dbname, check $files files arrived"
  echo "  ssh: $php renders all $addresses addresses through $target/db.sqlite; each must match expected.tsv"
  echo "  ssh: current -> releases/$release (one rename)"
  echo "  ssh: keep the live and previous releases, static releases and the newest $keep renderer releases; remove older ones with their databases"
  echo "Add --execute to do it."
  exit 0
fi

lock="$base/.deploy-lock"
"${ssh_cmd[@]}" "mkdir -p '$base' && mkdir '$lock' 2>/dev/null && echo '$release' > '$lock/owner'" || {
  echo "another deploy holds ~/$lock (release $("${ssh_cmd[@]}" "cat '$lock/owner' 2>/dev/null" || true)); if none is running, remove that folder and try again" >&2
  exit 1
}
release_lock() { "${ssh_cmd[@]}" "rm -f '$lock/owner' && rmdir '$lock'" || echo "could not remove ~/$lock; remove it by hand" >&2; }
trap release_lock EXIT

"${ssh_cmd[@]}" "mkdir -p '$base/releases' '$base/db' && chmod 755 '$base/releases' '$base/db'"
previous=$("${ssh_cmd[@]}" "cd '$base' && if [ -L current ]; then readlink current; elif [ -e current ]; then echo NOT-A-LINK; fi")
[ "$previous" != "NOT-A-LINK" ] || { echo "~/$base/current is not a symlink; move it aside by hand first" >&2; exit 1; }
runtime=$("${ssh_cmd[@]}" "$php -r 'echo PHP_VERSION, \" \", class_exists(\"SQLite3\") ? \"sqlite3\" : (extension_loaded(\"pdo_sqlite\") ? \"pdo_sqlite\" : \"none\");'")
echo "server PHP (command line): $runtime"
case "$runtime" in *" none"|"") echo "the server's PHP has no SQLite; not deploying" >&2; exit 1 ;; esac

# A fresh folder and a fresh database name: nothing live or kept for rollback can be overwritten.
"${ssh_cmd[@]}" "mkdir '$target'" || { echo "~/$target already exists; pick another --release" >&2; exit 1; }
"${ssh_cmd[@]}" "[ ! -e '$base/db/$dbname' ]" || { echo "~/$base/db/$dbname already exists; pick another --release" >&2; exit 1; }
rsync -t --chmod=F644 -e "$rsync_ssh" "$db" "$user@$host:$base/db/$dbname"
rsync -rlpD --chmod=D755,F644 --delete --exclude=/db.sqlite -e "$rsync_ssh" "$pack/release/" "$user@$host:$target/"
"${ssh_cmd[@]}" "ln -s '../../db/$dbname' '$target/db.sqlite'"
remote_files=$("${ssh_cmd[@]}" "find '$target' -type f | wc -l")
[ "$remote_files" -eq "$files" ] || { echo "upload count $remote_files != local $files; not switching" >&2; exit 1; }

expected=$(awk -F'\t' '{print $1" "$2" "$3}' "$pack/expected.tsv")
got=$(cut -f3 "$pack/expected.tsv" | "${ssh_cmd[@]}" "cd '$target' && $php app/check.php")
if [ "$got" != "$expected" ]; then
  echo "trial check failed: the server's render differs from the build for these addresses:" >&2
  diff <(printf '%s\n' "$expected") <(printf '%s\n' "$got") | grep '^>' | head -20 >&2 || true
  echo "nothing switched; ~/$target and ~/$base/db/$dbname are uploaded but not live" >&2
  exit 1
fi
echo "trial check: all $addresses addresses match the build"

# The one switch. The temporary link is named for this release, and the lock keeps other runs out.
"${ssh_cmd[@]}" "cd '$base' && ln -sfn 'releases/$release' '.current.$release' && mv -Tf '.current.$release' current && readlink current"
echo "Switched to $release with $dbname. Check: curl -sI https://fcc-wireless.dhk.io/ | head -1"

# Keep releases and their databases as pairs (see the header for the policy).
"${ssh_cmd[@]}" "cd '$base' && bash -s -- '$keep' '$release' '${previous#releases/}'" <<'KEEP'
set -eu
keep=$1 live=$2 prev=$3
cd releases
n=0
for r in $(ls -1t); do
  [ -d "$r" ] && [ -f "$r/app/renderer.php" ] && [ -L "$r/db.sqlite" ] || continue
  n=$((n + 1))
  [ "$r" = "$live" ] || [ "$r" = "$prev" ] || [ "$n" -le "$keep" ] && continue
  rm -rf -- "$r"
  echo "removed release $r"
done
used=" "
for r in *; do
  [ -L "$r/db.sqlite" ] && used="$used$(basename "$(readlink "$r/db.sqlite")") "
done
[ -L ../db/current.sqlite ] && used="$used$(basename "$(readlink ../db/current.sqlite)") "
cd ../db
for f in fcc-wireless-*.sqlite; do
  [ -f "$f" ] || continue
  case "$used" in *" $f "*) ;; *) rm -- "$f"; echo "removed database $f" ;; esac
done
KEEP
if [ -n "$previous" ]; then
  echo "To switch back: ssh -p 21098 $user@$host \"cd $base && ln -sfn '$previous' .current.back && mv -Tf .current.back current\""
fi
