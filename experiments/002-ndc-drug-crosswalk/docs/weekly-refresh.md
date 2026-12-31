# Weekly refresh

`scripts/weekly-refresh.sh` keeps the NDC crosswalk current without anyone downloading by
hand. Once a week it asks each source whether it has changed. It downloads only the sources
that did, builds that snapshot and checks it against the last one. Then it stops before
BigQuery, unless it was started with `--publish`.

## How often each source changes

| Source | Publisher's cadence | How the refresh tells it changed |
|---|---|---|
| FDA NDC Directory (`ndctext.zip`, `ndc_excluded.zip`) | daily: "the NDC directory which is updated daily" ([FDA](https://www.fda.gov/drugs/drug-approvals-and-databases/national-drug-code-directory)) | HTTP `Last-Modified` |
| FDA NSDE | daily: "The report is updated every day" ([FDA](https://www.fda.gov/industry/structured-product-labeling/nsde)) | HTTP `Last-Modified` on FDA's fixed zip address |
| RxNorm Current Prescribable Content | monthly, first Monday, with weekly updates that this pipeline doesn't use ([NLM](https://www.nlm.nih.gov/research/umls/rxnorm/docs/rxnormfiles.html)) | HTTP `Last-Modified` |
| VA MED-RT Core XML | dated releases; the one checked on 2026-12-14 was 2026.11.02 ([NCI EVS](https://evs.nci.nih.gov/ftp1/MED-RT/)) | HTTP `Last-Modified` on the fixed `Core_MEDRT_XML.zip` address |
| NLM MeSH (`desc<year>.zip`, `supp<year>.zip`) | descriptors yearly; "MeSH XML Supplemental Concept Records (SCR) are updated daily (Monday - Friday)" ([NLM](https://www.nlm.nih.gov/databases/download/mesh.html)). The year in the address moves with NLM's production year, so the refresh finds the year itself (below) | HTTP `Last-Modified` |
| NADAC | weekly: "We update the National Average Drug Acquisition Cost (NADAC) data and comparison data weekly" ([CMS](https://www.medicaid.gov/medicaid/nadac)) | catalogue `modified` date |
| MDRP product file | quarterly: the page refers to "the last quarterly update of the Drug Products in the Medicaid Drug Rebate Program (MDRP) database" ([CMS](https://www.medicaid.gov/medicaid/prescription-drugs/medicaid-drug-rebate-program/medicaid-drug-rebate-program-data)) | catalogue `modified` date |
| SDUD | quarterly, one dataset per year; CMS states no fixed schedule ([CMS](https://www.medicaid.gov/medicaid/prescription-drugs/state-drug-utilization-data)) | catalogue `modified` date |
| ASP payment limits and NDC–HCPCS crosswalk | quarterly (January, April, July, October), posted a few weeks before the quarter, with later revisions; the January 2027 files are dated 2026-12-07 ([CMS](https://www.cms.gov/medicare/payment/part-b-drugs/asp-pricing-files)) | none: no stable address, still placed by hand |

In practice a weekly snapshot holds the FDA files and NADAC every week, RxNorm once a
month, and MDRP and SDUD a few times a year. If a source's date is unchanged it is not
downloaded. If its date changed but its bytes match the last copy, it is downloaded and
then dropped. If a source gives no date, it is downloaded and kept only when its SHA-256
differs. A source left out of a snapshot is normal: its layer isn't refreshed and no
history is closed.

NSDE used to be placed by hand. The refresh downloads FDA's zip from the address on FDA's
NSDE page and keeps the one CSV inside it as `nsde_<yyyymmdd>.csv`. If the zip ever holds
more or fewer than one CSV, that source is reported and skipped. This address was taken
from FDA's page and has not yet been fetched by this code: the first real run checks it.

NLM's MeSH files are named by production year, and a year's address stops working when NLM
moves on: on 2026-12-15 the 2027 addresses redirected to an error page, and by 2026-12-29 the
2026 ones did too. So for each of `desc` and `supp` the refresh tries next year's file first, then
each earlier year down to the newest year already in `raw/` (never an older one). The first year
that is unchanged or downloads as a real zip settles that file, and the others show `skipped`, or
`unavailable` when they didn't download. A year that downloads goes into the snapshot like any
other file, so next year's MeSH arrives without a code change. When no year works, the build keeps
the last good files from `raw/`, the source shows `failed`, and the result has a `warnings` line
naming the file kept; the exit code stays 0. It needs a look only when there is no earlier file to
keep, or when from 1 March the newest file held is from an earlier year than the snapshot (NLM
released 2026 MeSH XML on 15 January 2026, so by March the old year has been replaced). A weekly dry
run lists next year's files as `new` until NLM publishes them.

ASP stays manual. The result has a `reminders` line when the next quarter's ASP files are
probably posted but none are in `raw/`. To add them, follow runbook phase 2 in a snapshot
of their own (`raw/<date>/`, then `register`, then `build`) between two weekly runs.

## What one run does

1. Refuses to start if a folder in `raw/` has no `manifest.json`, or an earlier snapshot
   is downloaded but not built. It doesn't build out of order.
2. Skips the run if the last snapshot is less than `--min-days` (6) days old. This makes a
   retry later in the week harmless.
3. Asks each source for its date and compares it with the last snapshot that downloaded
   that address.
4. Downloads what changed into `data/.weekly-staging/<date>/`, compares SHA-256, and moves
   the changed files into `raw/<date>/` with a manifest. If nothing changed, there is no
   snapshot and the status is `nothing-new`.
5. Builds the snapshot with `--workers 1`, because it runs unattended and slow is fine.
6. Compares the build with the last one. Any of these sends it to `needs-a-look`:
   - a missing or unexpected column the last build didn't have;
   - a gold table that lost more than 10% of its rows or went to zero;
   - over 500 rejects for a reason the last build didn't have;
   - a source that failed to download (MeSH only when no earlier file can stand in, or the one
     held is a year old; see above).
7. Without `--publish`, it stops at `built-waiting-for-load`. The changelog entry
   (`runbook.md`, "Changelog") and gate C then load it.
8. With `--publish`, and only after a clean step 6, it runs `bq-sync` as a dry run. If that
   shows any difference, it stops (gate B). Otherwise it runs `bq-load <date> --execute`,
   then `bq-check <date>`.
   It does not write or check the changelog entry, so with `--publish` the entry follows the load.

| Exit | Meaning |
|---|---|
| 0 | `nothing-new`, `too-soon`, `already-built`, `built-waiting-for-load` or `published` |
| 1 | an error (the reason is in the log) |
| 2 | `needs-a-look`: read `attention` in the result |

Each run appends to `$DATA/logs/weekly-refresh.log` and writes the result to
`$DATA/logs/weekly-refresh.last.json`. The run also shows in the shared `ce-run` log. It
holds the heavy lock for the whole run, so it waits for any other build on lobster.

## On lobster

The cron runs from its own worktree, `/home/dhk/src/ce-ndc-cron`, detached at a commit you
choose. A branch switch in another session can't change what runs at night. Its data is the
one NDC data folder in `ce-ndc`, which must carry the `shared` marker (`ndcx --data <folder>
data-root shared --execute`, once, which also names it in `~/.config/ndcx/shared-data.json`);
the refresh refuses any other folder, and holds `$DATA/.ndcx.lock` so a hand-run download or
rebuild can't start beside it. If the build finds a family in `sources.EXPECTED_FROM` that was
never loaded, or a downloaded file that does not parse, it stops before gold and the run ends
as `needs-a-look`.

```bash
git -C /home/dhk/src/computational-experiments fetch origin
git -C /home/dhk/src/computational-experiments worktree add --detach /home/dhk/src/ce-ndc-cron origin/main
cd /home/dhk/src/ce-ndc-cron/experiments/002-ndc-drug-crosswalk && uv sync --extra dev && uv run pytest -q
DATA=/home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk/data \
  /home/dhk/src/ce-ndc-cron/experiments/002-ndc-drug-crosswalk/scripts/weekly-refresh.sh --dry-run
```

The dry run downloads nothing. It lists each source as `new`, `changed`, `unchanged` or
`no-date`. Drop `--dry-run` to download and build. Then load by runbook phases 4 and 5.

To update the code the cron runs:
`git -C /home/dhk/src/ce-ndc-cron fetch origin && git -C /home/dhk/src/ce-ndc-cron switch --detach origin/main`.

Cron runs on lobster's clock, which is UTC. The main run is Tuesday 10:00, after RxNorm's
first-Monday release and clear of the FCC download on Mondays. A Wednesday retry does
nothing if Tuesday already made a snapshot.

Each line runs through `scripts/ce-alert` (repo root, the cron checkout's own copy), so a run that
ends with any exit but 0 adds one Todoist task, due today, priority 1, with the exit code and the
last 40 lines of output. Exit 2 (`needs-a-look`) counts: the 2026-12-29 run ended that way and nobody
heard, because cron sent its output to `/dev/null`. `--parent` files the alert under the NDC project
task, so it sits beside the weekly "Run:" subtasks and not under Experiment 001's; the token and the
default labels come from `~/.config/ce-alert/todoist.env` (set-up and the fallback to
`~/ce-alerts.log`: `experiments/001-spatial-density/docs/weekly-snapshots.md`, "Alerts when a run fails").
Put the real task ID in the crontab, not here.

```
0 10 * * 2 /home/dhk/src/ce-ndc-cron/scripts/ce-alert --name "ndc weekly refresh" --parent <NDC task id> --labels operational -- env DATA=/home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk/data /home/dhk/src/ce-ndc-cron/experiments/002-ndc-drug-crosswalk/scripts/weekly-refresh.sh
0 10 * * 3 /home/dhk/src/ce-ndc-cron/scripts/ce-alert --name "ndc weekly refresh retry" --parent <NDC task id> --labels operational -- env DATA=/home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk/data /home/dhk/src/ce-ndc-cron/experiments/002-ndc-drug-crosswalk/scripts/weekly-refresh.sh
```

Test the wiring once after editing the crontab, without running the refresh:
`/home/dhk/src/ce-ndc-cron/scripts/ce-alert --name "ndc alert test" --parent <NDC task id> --labels operational -- false`
should add one task under the NDC task; close it afterwards. The full output of every run stays in
`$DATA/logs/weekly-refresh.log`.

To have the cron also load BigQuery, add `--publish` to both lines. This replaces gate C
for clean weeks: a week that needs a look still stops before BigQuery. Readers can see a
mix of snapshots while a load runs (12 minutes on 2026-12-08).
