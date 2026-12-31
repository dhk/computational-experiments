# Weekly snapshots

The FCC rebuilds the complete ASR and ULS files every Sunday and keeps no archive of
past weeks, so a week that isn't downloaded can't be recovered. Observed changes
(`fact_registration_change`, the SCD2 histories, and the map's planned Changes mode)
need one snapshot per week.

`scripts/weekly-snapshot.sh` runs `python -m fccasr.weekly`, which:

- asks the FCC for each source's `Last-Modified` date without downloading;
- skips the week if `$DATA/raw/<date>/` (ASR) or `$DATA/uls/raw/<date>/` (ULS) has a
  `manifest.json`, and leaves alone a folder that exists without one (exit 2);
- otherwise runs the same download as `fccasr acquire` and `fccasr uls-acquire`, so each
  manifest records `retrieved_at` (issue #74);
- flags a download whose files come from different FCC builds (exit 2).

It never builds, loads BigQuery, publishes the map, uploads to Hugging Face, or deletes
anything. `scripts/weekly-release.sh` runs after it (see "The weekly site release" below); a week
can also be built by hand, in the build worktree:

```
DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data \
  /home/dhk/src/ce-build/experiments/001-spatial-density/scripts/build-snapshot.sh 2026-12-27
```

`build-snapshot.sh` detaches `ce-build` at `origin/main` itself (and refuses if the checkout
has uncommitted changes or is on a branch), runs `build` then `uls-build`, checks that both
reports record that commit, and prints `fccasr delta` for the week. Each report records the
commit and, under `memory`, where its memory trace is. To release the week, run
`scripts/release-checkout.sh <date>` in `ce-publish` first, so publishing uses the same code.

## On lobster

```
DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data \
  /home/dhk/src/computational-experiments/experiments/001-spatial-density/scripts/weekly-snapshot.sh --dry-run
```

Drop `--dry-run` to download. Each run appends to `$DATA/logs/weekly-snapshot.log` and
a line to the shared `ce-run` log. A lock file stops two runs overlapping.

Cron (America/Los_Angeles): Sunday 22:00, with a Monday 06:00 retry that skips if
Sunday already got the week.

```
CRON_TZ=America/Los_Angeles
0 22 * * 0 DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data /home/dhk/src/computational-experiments/experiments/001-spatial-density/scripts/weekly-snapshot.sh >/dev/null 2>&1
0 6 * * 1 DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data /home/dhk/src/computational-experiments/experiments/001-spatial-density/scripts/weekly-snapshot.sh >/dev/null 2>&1
```

`CRON_TZ` works in cronie; Debian and Ubuntu's cron ignore it and use the system time
zone (`timedatectl`).

## The weekly site release

`scripts/weekly-release.sh` takes the newest week with both downloads and stops (exit 2) if either
download mixes files from more than one FCC build (`python -m fccasr.weekly --check-week`), so a
flagged week waits for a look by hand. Otherwise it builds the week with
`build-snapshot.sh` in `ce-build` if it has no build reports, then runs `site-release.sh` in
`ce-fcc-site-release`: `site-export` and `render` for that ASR week and the same ULS week, the Astro build
with every page check (`npm test`), `pack-site.py --map` (the map is the home page), and
`deploy-renderer.sh --execute`, whose trial check on the server must pass before the site switches.
Then it checks that https://fcc-wireless.dhk.io/meta.json shows the week. If the site already shows
it, the run stops at once, so the Tuesday retry costs nothing. It deploys without asking (DHK,
2026-12-27). It never touches DNS.

## The weekly dataset release

After the site, `weekly-release.sh` runs `dataset-release.sh`. It puts `ce-publish` on the commit that
built the week (`release-checkout.sh`), then, from there, with `--execute` and no questions:

1. `fccasr release <date>` writes the release manifest.
2. It checks that every BigQuery table the DDL and loads would touch already exists. A missing one is a
   first load, which waits for DHK: the run stops with exit 3 and changes nothing.
3. ASR: `ddl --apply`, `bq-load --layers bronze,silver,gold`, `describe`. ULS: `publish-uls.sh
   --include-public` (`uls-ddl`, `uls-bq-load`, `uls-describe`, the map views, `retention --check`).
4. `release-mark`, then `parity --expect-public --execute --no-hf`: BigQuery against the manifest, before
   anything goes to Hugging Face. This is a billed read of every silver and gold column.
5. `hf-stage` into `/home/dhk/data/hf-stage/<date>-<time>`, `release-stage`, `hf upload` to
   `davehk/fcc-wireless-towers-and-links` (removing `data/` files the week no longer has), a new tag
   `snapshot-<date>` (never moved), and `parity --no-bigquery` on that tag.
6. It writes `$DATA/release/<date>/published.json`; a week with that file is skipped.

It stops at the first failure. It never creates datasets or changes who can read anything: the BigQuery
grants and the Hugging Face repo's visibility stay as DHK set them. Hugging Face needs a token on lobster
(`hf auth login`, or `HF_TOKEN` in the cron line). Log: `$DATA/logs/dataset-release.log`.
DHK's standing yes for this weekly load and upload is given by merging it.

Set up once on lobster:

```
git -C /home/dhk/src/computational-experiments fetch origin
git -C /home/dhk/src/computational-experiments worktree add --detach /home/dhk/src/ce-fcc-site-release origin/main
mkdir -p ~/.config/fcc-wireless && chmod 700 ~/.config/fcc-wireless
# ~/.config/fcc-wireless/deploy.env, mode 600: FCC_SITE_USER=..., FCC_SITE_HOST=..., FCC_SITE_KEY=/abs/key
DATA=... /home/dhk/src/computational-experiments/experiments/001-spatial-density/scripts/weekly-release.sh --dry-run
```

The deploy key must work without a passphrase prompt, since cron has no terminal.

Cron (America/Los_Angeles), after the Monday 06:00 download retry, with a Tuesday retry. lobster's clock is
UTC and Ubuntu's cron ignores `CRON_TZ`, so there these run at `30 15 * * 1` and `30 15 * * 2` (15:30 UTC:
07:30 PST, 08:30 PDT, still after the download retry). The site worktree is `ce-fcc-site-release`: `ce-site`
was already taken by another session's worktree when this was set up (2026-12-28).

```
30 7 * * 1 DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data /home/dhk/src/computational-experiments/experiments/001-spatial-density/scripts/weekly-release.sh >/dev/null 2>&1
30 7 * * 2 DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data /home/dhk/src/computational-experiments/experiments/001-spatial-density/scripts/weekly-release.sh >/dev/null 2>&1
```

A failed run leaves the live site as it was (the deploy switches only after its trial check) and
writes the reason to `$DATA/logs/weekly-release.log`.

## Alerts when a run fails

Cron discards the output above, so a failed run shows up only in the logs. `scripts/ce-alert` (repo
root) wraps a cron job: it says nothing when the job passes, and when it fails it adds one Todoist task,
due today, priority 1, with the job name, exit code and the last 40 lines of output. Without a token, or
when Todoist can't be reached, the alert goes to `~/ce-alerts.log` instead.

`scripts/cert-check.sh` covers the other silent job: acme.sh renews the HTTPS certificates on the
Namecheap host and its cron output goes nowhere. Run daily, it fails when a certificate for
fcc-wireless.dhk.io or drugs.dhk.io has fewer than 21 days left (renewal normally happens with about 30).

Set up once on lobster: `~/.config/ce-alert/todoist.env`, mode 600, never in the repo:

```
TODOIST_TOKEN=...                       # Todoist Settings > Integrations > Developer
TODOIST_PARENT_ID=...                   # optional; file each alert as a subtask of this task
TODOIST_PROJECT_ID=...                  # optional; a project ID, used only without a parent; else the Inbox
TODOIST_LABELS=operational              # optional, comma-separated
```

For Experiment 001, DHK chose to file alerts as subtasks of the task that holds the weekly "Run:"
subtasks (2026-12-30), so a failure sits beside the runs. Both IDs must be real: a task ID given as
`TODOIST_PROJECT_ID` is refused (`PROJECT_NOT_FOUND`), and the alert then falls back to `~/ce-alerts.log`.

Test it with a job that fails: `scripts/ce-alert --name "alert test" -- false` should add one task.

The cron lines on lobster (UTC), with each job wrapped. Cron passes each command to `sh`, so the
paths are written out in full:

```
0 6 * * 1 /home/dhk/src/computational-experiments/scripts/ce-alert --name "fcc weekly download" -- env DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data /home/dhk/src/computational-experiments/experiments/001-spatial-density/scripts/weekly-snapshot.sh
0 14 * * 1 /home/dhk/src/computational-experiments/scripts/ce-alert --name "fcc weekly download retry" -- env DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data /home/dhk/src/computational-experiments/experiments/001-spatial-density/scripts/weekly-snapshot.sh
30 15 * * 1 /home/dhk/src/computational-experiments/scripts/ce-alert --name "fcc weekly release" --log /home/dhk/src/computational-experiments/experiments/001-spatial-density/data/logs/weekly-release.cron.log -- env DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data CE_SITE=/home/dhk/src/ce-fcc-site-release /home/dhk/src/ce-fcc-site-release/experiments/001-spatial-density/scripts/weekly-release.sh
30 15 * * 2 /home/dhk/src/computational-experiments/scripts/ce-alert --name "fcc weekly release retry" --log /home/dhk/src/computational-experiments/experiments/001-spatial-density/data/logs/weekly-release.cron.log -- env DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data CE_SITE=/home/dhk/src/ce-fcc-site-release /home/dhk/src/ce-fcc-site-release/experiments/001-spatial-density/scripts/weekly-release.sh
0 16 * * * /home/dhk/src/computational-experiments/scripts/ce-alert --name "HTTPS certificate check" -- /home/dhk/src/computational-experiments/experiments/001-spatial-density/scripts/cert-check.sh
```

lobster also runs a daily download, `/home/dhk/bin/fcc-daily-download.sh` at 14:00 UTC, which lives outside the
repo. It fetches the FCC's daily files into `$DATA/daily/<date>/`, logs to `$DATA/logs/daily-download.log`, and exits 1
when a request fails, no file is found or `DATA` is unset (a file that answers other than 200 counts as missing, not
failed). It needs `DATA` like the other jobs, and is wrapped the same way, so a failure raises a Todoist task the day
it happens rather than at the Monday release:

```
0 14 * * * /home/dhk/src/computational-experiments/scripts/ce-alert --name "fcc daily download" -- env DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data /home/dhk/bin/fcc-daily-download.sh
```

The two download lines are Sunday 22:00 and Monday 06:00 Pacific in UTC. Keep whatever download times are installed now; only the wrapping is new. `weekly-snapshot.sh` exits 2 when a download needs a look, which
raises an alert too.

## The weekly change report

`site-export` also writes the week-over-week change report into the export's `changes/` folder
(`src/fccasr/site_changes.py`), so every weekly site release publishes it with no step of its own:
`/changes/` (every week), `/changes/<snapshot date>/` with its Markdown twin, JSON and two CSV files of every
change row, `/changes/latest.md` and `/changes/latest.json` (the newest week at a fixed address), and an Atom
feed at `/changes/feed.xml`. Each week says in sentences, then in tables, what changed in structures (by kind,
state, type and status) and licences (records by kind, status moves, radio service, fields changed, the licences
with the most changed records), and which counts are at least twice or at most half the average of up to four
earlier weeks. It reads only the gold change facts (`fact_registration_change`, `uls_fact_change`) that `build`
and `uls-build` already write, so its counts match `fccasr delta`, BigQuery and Hugging Face, and it is rebuilt
in full from them each week. No licensee name is shown; owner names only where gold publishes them.
