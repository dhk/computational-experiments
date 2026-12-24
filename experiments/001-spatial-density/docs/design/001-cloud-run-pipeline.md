# Weekly release as a Cloud Run job

Status: draft, 2026-12-07. Goal: the weekly FCC ASR and ULS release runs in Google Cloud from
Monday 2026-12-14, with no laptop awake and no one tapping through it. Until DHK says go live,
lobster's cron keeps running the weekly download (`scripts/weekly-snapshot.sh`, PR 83).

This packages today's commands as they are. Tidying them into one CLI is #88, and when #88 lands
the job's script shrinks to a few calls; nothing here waits for it.

## What runs

One Cloud Run job, `fcc-weekly`, in project `computational-experiments`, region `us-central1`.
Its container runs `cloud/run-weekly.sh`, which does what the launch runbook does by hand:

| Step | Command | Stops the run when |
|---|---|---|
| Restore state | `gcloud storage rsync gs://ce-fcc-data-backup/001/data` to the job's disk | the copy fails |
| Download | `python -m fccasr.weekly` | exit 2 (a folder needs a look, or mixed FCC builds) |
| Already done? | `release/<date>/published.json` exists | never: exits 0, nothing to do |
| Build | `build <ASR date>`, `uls-build <ULS date>` | any error |
| Check | `checks/sanity.py`, `scripts/uls_flag_counts.py`, `checks/contact_scan.py --strict` | sanity STOP, or a contact STOP (runbook step 4's rule) |
| Release | `release`, `parity --no-bigquery --no-hf` | local parity fails |
| Row counts | `checks/rowcount_guard.py` against the previous release | a gold or cumulative silver table missing, empty, or moved more than 5% |
| BigQuery | `datasets`, `ddl --apply`, `bq-load`, `describe`, `publish-uls.sh --include-public`, `release-mark` | any error; the loads also refuse files that don't match the manifest, and fail on an expiration (#60) |
| BigQuery parity | `parity --expect-public --execute --no-hf` | anything but `parity OK` |
| Hugging Face | `hf-stage`, `release-stage`, `hf upload --delete "data/**"` | staging or the manifest check fails |
| Full parity | `parity --expect-public --execute` | anything but `parity OK` |
| Tag | `hf repos tag create snapshot-<date>` | the tag exists: a public tag is never moved (runbook step 15) |
| Tag parity | `parity --hf-revision snapshot-<date>` | anything but `parity OK` |
| Save state | `gcloud storage rsync` back to the bucket, also after a failure | |

Bronze still goes only to the private `fcc_wireless_bronze`; the bucket is private too.

**Dry run.** With `RUN_MODE=dry-run` (how the job is created) every step down to the release
manifest and the row-count guard runs for real on the job's disk, every BigQuery and Hugging Face
step prints what it would do, and nothing is saved back to the bucket. `go-live` sets
`RUN_MODE=execute`.

**Reruns.** Safe: the weekly download skips a week it has, the SCD2 merges skip a merged snapshot,
a release manifest that exists skips the builds, and the loads replace the snapshot's partition.
The job has no automatic retries: a run that fails partway, perhaps after BigQuery and before
Hugging Face, should be read before it runs again (`gcloud run jobs execute fcc-weekly`).

## Who checks the numbers now

The runbook stops for DHK at every `--execute`, and CLAUDE.md says silver goes public only after
his row-count check. An unattended job cannot ask, so the stops become checks that fail the run:

- `contact_scan.py --strict` applies step 4's rule (any `SHOULD BE EMPTY` column; an email, phone or
  PO box hit anywhere; a street hit outside `entity_name` and `licensee_name`). Columns DHK checks
  privately and clears go in `checks/contact_scan_allow.tsv`, which is empty today.
- `rowcount_guard.py` stands in for the row-count look: 5% a week is the default tolerance
  (`MAX_ROW_CHANGE`). Per-snapshot silver tables are printed, never a stop, because the manifest
  already allows a record type to be absent from a week's FCC files.
- Parity gates each destination as it does by hand.

**Decided 2026-12-07 (DHK):** the job publishes on its own once these pass. Nobody looks at a week
before it goes public, so the checks above are the only stop, and a mistake they miss is undone
after the fact, as the next section says.

## Undoing a bad week

What can be undone, and for how long:

| Destination | How | How long |
|---|---|---|
| BigQuery | Time travel: read a table as it was before the load (`FOR SYSTEM_TIME AS OF`), copy that version out with `bq cp 'dataset.table@<epoch ms>'`, check it, then put it back | The dataset's time travel window: 7 days by default, settable from 2 to 7. After that, 7 more days of fail-safe, recoverable only through Google Cloud Customer Care |
| Hugging Face | Every upload is a commit and the history is kept; `snapshot-<date>` tags mark each week. Undo with a new commit that puts back the previous tag's files, and delete the bad week's tag | No limit |
| State bucket | Object versioning keeps each overwritten file | 30 days (the bucket's lifecycle rule) |

Sources: [BigQuery time travel and fail-safe](https://docs.cloud.google.com/bigquery/docs/time-travel),
[accessing historical data](https://docs.cloud.google.com/bigquery/docs/access-historical-data),
[Hugging Face uploads](https://huggingface.co/docs/huggingface_hub/guides/upload).

Limits, so this is not oversold:

- **Exposure is not undone.** Anyone who queried or downloaded the bad week keeps it. Rolling back
  fixes wrong numbers; it is no remedy for personal data that got out. That is why the contact scan
  stops the run before anything is loaded, rather than relying on a rollback.
- **Whole tables only.** BigQuery restores an entire table, never one partition. For a per-snapshot
  table the bad week is its own partition, so removing that week's partition is the simpler undo
  (`bq rm 'dataset.table$YYYYMMDD'`, a delete, so DHK's yes first). Silver's cumulative tables and
  gold are replaced whole each week and need the time-travel restore.
- **A restore copy may drop partitioning and tags** (per Google's page), and replacing a table drops
  column descriptions, so after putting a table back run `fccasr describe` and check
  `fccasr parity`. The restore has not been rehearsed: do it once on a scratch table before relying
  on it.
- **Check each Monday's run that week.** A run left unchecked past the time travel window can only
  come back through Customer Care. Confirm the three datasets' windows with the runbook's read-only
  check (launch-runbook, "time travel hours"); `default` means 7 days.

The job writes `bigquery_before` (the UTC time just before its first BigQuery write) into
`release/<date>/published.json` and its log, so a restore knows which moment to go back to.

## What stays on lobster

- **The map** (`fccasr publish --execute` to `gh-pages`). The map's grid layer comes from
  `fccasr density`, whose output for 2026-11-29 is committed under `results/`. A new week has no
  grids, so publishing it from the job would drop the grid layer. Running `density` in the job
  means committing results from the job, which needs a GitHub token and a decision on whether the
  grids should follow every week. Until then the map is republished by hand.
- Rebuilds (`rebuild`, `uls-rebuild`), suppressions changes, and anything the runbook's GAP covers
  (a new column on a partitioned per-snapshot table). The job only adds one week at a time, and it
  pulls only the newest week's zips: older raw zips stay in the bucket.
- Public access grants (`bq-public`, Hugging Face visibility). Both are set already; parity checks
  them every week.

## State: one bucket, one writer

The data folder that lives on lobster today moves to `gs://ce-fcc-data-backup/001/data/`, the
bucket #41 proposed (private, versioned, noncurrent versions deleted after 30 days). The job copies
it to its own disk at the start and back at the end. Not copied down: older weeks' raw zips (their
`manifest.json` files are, so the download knows the week is done), `.duckdb_tmp/`, `site/` and
`pages/`. New raw zips are copied up, so #41's raw backup happens every week as a side effect.

Only one place may write that state. Before go-live it is lobster; after, it is the job. So the
order is: switch off lobster's cron, seed the bucket from lobster, go live. After go-live, any
manual work on lobster starts with a copy down from the bucket.

## Size and time

- **8 vCPU, 32 GiB.** The ULS build was killed at 15.5 GB on lobster before PR 20; since PR 20
  DuckDB takes half the memory it sees (`duck.py`) and spills the rest to disk. Lobster (about
  15 GB, 4 cores) now finishes. 32 GiB is headroom, and 32 GiB with 8 vCPU is Cloud Run's maximum
  ([quotas](https://docs.cloud.google.com/run/quotas)). Size down after the first real run.
- **100 GiB ephemeral disk** at `/work` for the data folder, DuckDB's spill and the staging folder.
  Cloud Run's own filesystem is held in memory; the ephemeral disk is not, and is the largest a
  volume may be ([ephemeral disk](https://docs.cloud.google.com/run/docs/configuring/jobs/ephemeral-disk)).
  Second generation only, which jobs use by default. The first deploy in a region grants the
  project 100 GiB of quota there.
- **Six hours a run.** The task timeout can go to 168 hours
  ([task timeout](https://docs.cloud.google.com/run/docs/configuring/task-timeout)). How long the
  builds take is not recorded here: the lobster run log has it (see the commands below).

Unknown until the first dry run: whether DuckDB reads the job's memory as 32 GiB (the run prints
`nproc` and `free -g` first), and the data folder's size (the `seed` step prints `du`).

## Schedule

Two Cloud Scheduler triggers, Monday 06:00 and 14:00 America/Los_Angeles, call the Cloud Run Admin
API as `fcc-weekly-scheduler`. The FCC posts the complete files on Sunday, and lobster's cron
already uses Sunday 22:00 with a Monday 06:00 retry. The 14:00 run is a no-op once the week is
published, and starts after the 06:00 run's six-hour limit, so they never overlap. A manual
`execute` while a scheduled run is going would overlap: don't.

## Identity and secrets

- `fcc-weekly` runs the job: BigQuery job user on the project; data owner on the three
  `fcc_wireless*` datasets (granted with `GRANT ... ON SCHEMA`, nothing project-wide); object admin
  on the bucket; access to one secret. Data owner, not editor, because `datasets`, `retention` and
  `release-mark` update dataset descriptions and expirations. Data owner can also change a
  dataset's sharing; parity checks bronze is private every week.
- `bq` and `gcloud` sign in as that service account from the metadata server: no key file.
- `hf-token` in Secret Manager, exposed to the job as `HF_TOKEN`. DHK adds the value himself; a
  fine-grained token limited to `davehk/fcc-wireless-towers-and-links` is enough.
- No GitHub token: the image clones the public repo when it is built, and the map stays on lobster.

## The image

`cloud/Dockerfile` (Python 3.12, Google Cloud CLI, uv) clones the repo at one commit (`GIT_REF`)
when Cloud Build builds it, so an image is exactly one commit, and the build reports and release
manifest record that commit as they do on lobster. A merge to `main` does not reach the job until
the image is rebuilt and the job updated: an explicit deploy, which is the point.

## Steps, all from lobster

Each `cloud/setup.sh` step prints its commands; add `--execute` to run them. Every `--execute`
creates or changes something in GCP, so each one is DHK's call. The ephemeral disk needs an
up-to-date `gcloud`.

1. `apis`, `bucket` (skip the create if #41 made it), `accounts`, `secret`, then add the token.
2. `image` with `REF` set to a commit on `main`, then `job`, then `schedule` (created paused).
3. `seed` (prints `du`, then gcloud's own dry run), then `dry-run`: one real dry run in the cloud.
4. Go live, before Sunday 2026-12-13 22:00 PT or after lobster's Sunday download: remove lobster's
   cron lines, check nothing heavy is running, `seed --execute` again, `go-live --execute`.

## Related

#88 (one CLI, comment with this recommendation), #41 (backup bucket, adopted here), #74
(download time, recorded by the weekly download since PR 83), #71 (BigQuery publish hardening).
