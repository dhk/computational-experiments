# Launch runbook: one rebuild, reload, publish and Hugging Face restage

Draft, 2026-12-06. Run this once, on lobster, after every launch-blocker PR has
merged. Each block is meant to be pasted whole into a terminal. Each block starts
by setting `D` and changing to the experiment folder, so it works on its own too.

**`STOP`** marks a step that needs DHK's yes before it runs: every `--execute`, the
Hugging Face upload, the tag move and the legacy delete. Everything before a STOP only reads, builds
locally or prints what it would do.

**`PLACEHOLDER`** marks a step that a still-open PR adds. When that PR merges, its
own description says what goes there. **`GAP`** marks something this draft could not
settle.

Snapshot for both ASR and ULS: `2026-11-29`.

## 0. Before you start

These must be merged into `main` first (state when this was written):

| Issue | What | PR |
|---|---|---|
| #62 | decoded azimuth columns | PR 75, merged (14ca175) |
| #63 | guard the BigQuery map views | PR 77, open (2b8d1e6) |
| #65, #67 | Hugging Face stager (`hf-stage`) and card on main | PR 76, open (5b5e8b3) |
| #60, #68 | clear partition expiry on `fcc_wireless*`; check `fcc_asr*` is private | PR 78, open (5fcd34c) |
| #61, #69 | null out-of-range ULS coordinates; anomaly flags | PR 79, open (4d414ac) |
| #66 | release manifest and parity gate | not yet open |
| #64 | contact-shaped strings: blank confirmed fields, after the private review in step 4 | not yet open |
| this runbook | `checks/sanity.py`, `checks/contact_scan.py`, `checks/lockstep.py` | this PR |

Check nothing heavy is running, then confirm the merges:

```bash
/home/dhk/src/ce-publish/scripts/ce-run --running
gh pr list --repo dhk/computational-experiments --state open
```

## 1. Sync the publish checkout

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
source /home/dhk/src/ce-publish/scripts/lobster-sync.sh
git -C /home/dhk/src/ce-publish log --oneline -8
```

`lobster-sync.sh` fetches, detaches at `origin/main` (it never checks out `main`,
which lives in `~/src/ce-ndc`), runs `uv sync` and leaves you in
`/home/dhk/src/ce-publish/experiments/001-spatial-density`. The log should show
every PR from step 0.

## 2. Check the raw snapshots are there

`rebuild` and `uls-rebuild` delete bronze, silver and gold under `$D` and rebuild
from raw. Since PR 47 they stop first if no raw snapshot is found, but look anyway:

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
ls "$D/raw" "$D/uls/raw"
```

Both should list `2026-11-29`.

**PLACEHOLDER (#74, not a launch blocker):** if its PR has merged, re-register the
ASR snapshot with its download time before rebuilding, as that PR describes
(`register 2026-11-29 --downloaded-at ...`; DHK says the ASR download was
2026-12-04).

## 3. Rebuild ASR, then ULS

ULS gold reads ASR gold, so ASR goes first. Both are heavy jobs, so they run under
`ce-run --heavy`, which takes the shared lock and logs the run.

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
/home/dhk/src/ce-publish/scripts/ce-run --heavy --note "launch rebuild ASR" -- \
  uv run fccasr --data "$D" rebuild \
&& /home/dhk/src/ce-publish/scripts/ce-run --heavy --note "launch rebuild ULS" -- \
  uv run fccasr --data "$D" uls-rebuild
```

## 4. Sanity counts and the contact scan

Both scripts only read, and print counts, never values.

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
uv run python checks/sanity.py --data "$D"
uv run python scripts/uls_flag_counts.py "$D"
uv run python checks/contact_scan.py --data "$D" --snapshot 2026-11-29
```

`scripts/uls_flag_counts.py` (PR 79) takes the data folder as a positional argument,
not `--data`. It prints the per-flag counts for #61 and #69 (`coordinate_status`,
`frequency_range_valid`, `height_suspect`, `licence_dates_inconsistent`). It checks
that no out-of-range coordinate is left in gold and that no geometry sits on an
invalid end, and compares gold `invalid_source` counts with the rejects. The audit
found 1 latitude and 4 longitudes out of range, and 1 path built on them.

`sanity.py` exits non-zero and ends with `STOP` unless all of these are 0:
`names_left` (ASR and ULS), `missing_links` (ASR and ULS), `bearing_ge_360`, and
`bad_coordinates` (ASR, ULS antennas, ULS paths). It also prints the snapshot
dates, every gold table's row count, the azimuth split by `azimuth_code`, and the
rejects counts. For comparison, the last run (commit f06b22e) reported
`names_left 0`, `missing_links 0` and `uls_rejects 32,211`; the azimuth split is new.
Before #62 the audit counted 29,839 rows filed as 999 and 90 others above 360.

`contact_scan.py` (#64) lists only columns with something to look at:
`SHOULD BE EMPTY` (a name-part or contact column that is not empty), `review` (a
value shaped like an email, phone number, street address or PO box), or
`site location (expected)` (a tower or licence site address, which the FCC
publishes as the site's location). Look at any `review` or `SHOULD BE EMPTY` row
privately in DuckDB, not in a chat or an issue.

**STOP** if `sanity.py` says STOP, or `contact_scan.py` finds a column that has to be
blanked before launch. That is #64's blanking PR, then this runbook from step 1.

**PLACEHOLDER (#66):** the release manifest is written here, from the rebuilt files,
once #66 lands.

## 5. BigQuery: clear expirations and check the legacy datasets are private (PR 78)

This has to run **before** any BigQuery load. After PR 78, `bq-load --execute` and
`publish-uls.sh --execute` end with `retention --check`. A load run first would
finish and then fail at that check.

Dry run. It lists every table, partition and dataset-default expiration on the three
`fcc_wireless*` datasets and prints the `ALTER`s that clear them. `legacy` (dry run
only) reads the `fcc_asr*` access lists and exits 1 if any is still public. Its
`--execute`, which only writes a "SUPERSEDED" description, is left out: step 13
deletes those datasets.

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
uv run fccasr --data "$D" retention
uv run fccasr --data "$D" legacy
```

Public read was removed from `fcc_asr` and `fcc_asr_silver` at 21:16Z, so `legacy`
should pass.

**STOP: needs DHK's yes.** This clears the expirations, then reads again and fails
if any is left. It changes no rows.

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
uv run fccasr --data "$D" retention --execute
```

Then check the 2026-11-29 partitions are still there. This only reads:

```bash
for ds in fcc_wireless fcc_wireless_silver fcc_wireless_bronze; do
  bq --project_id=computational-experiments query --use_legacy_sql=false --format=pretty \
    "select '$ds' as dataset, count(*) as tables_with_partition, sum(total_rows) as rows_in_partition
     from \`computational-experiments.$ds\`.INFORMATION_SCHEMA.PARTITIONS
     where partition_id = '20261129'"
done
```

Each dataset should show a non-zero `tables_with_partition`. Run it again after step 7.

## 6. BigQuery: dry run

Every command prints the `bq` commands it would run, and runs nothing.

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
uv run fccasr --data "$D" datasets
uv run fccasr --data "$D" ddl --apply
uv run fccasr --data "$D" bq-load 2026-11-29 --layers bronze,silver,gold
uv run fccasr --data "$D" describe --layers bronze,silver,gold
DATA="$D" SNAPSHOT=2026-11-29 ./publish-uls.sh --include-public
```

- `datasets` sets the dataset descriptions and licence line.
- `ddl --apply` creates missing tables only (`CREATE TABLE IF NOT EXISTS`).
- `bq-load` replaces the 2026-11-29 partition of each per-snapshot table, and replaces
  gold and cumulative silver whole. After each whole-table load it restores that
  table's descriptions.
- `publish-uls.sh --include-public` does the ULS DDL, the bronze, silver and gold
  loads, `uls-describe --layers bronze,silver,gold` (PR 79 changes the height
  descriptions in all three layers), and then `views --beams`, which rebuilds `v_tower_map`,
  `v_beam_wedge` and `v_microwave_path` in `fcc_wireless`.

Bronze goes to the private `fcc_wireless_bronze`. Only silver and gold are public.

**GAP:** a gold or cumulative silver table takes its new schema from the Parquet
file, so new columns arrive with the load. A *partitioned* per-snapshot table does
not: `ddl --apply` will not add a column to an existing table, and a partition load
with an extra column fails. If any blocker PR adds a column to a per-snapshot silver
or bronze table, that PR has to say how it reaches BigQuery (a migration, or
`--schema_update_option=ALLOW_FIELD_ADDITION`). PR 75 and PR 79 add columns to gold
only, so neither needs this.

The map views (PR 77) read `azimuth_code` and PR 79's coordinate columns, so they
have to be rebuilt **after** the ULS gold reload. `publish-uls.sh --include-public`
already ends with `views --beams`, after its loads. To see the view SQL on its own:

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
uv run fccasr --data "$D" views --beams
```

## 7. BigQuery: run it

**STOP: needs DHK's yes.** This replaces public tables in `fcc_wireless` and
`fcc_wireless_silver`.

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
uv run fccasr --data "$D" datasets --execute \
&& uv run fccasr --data "$D" ddl --apply --execute \
&& /home/dhk/src/ce-publish/scripts/ce-run --heavy --note "launch bq-load ASR" -- \
     uv run fccasr --data "$D" bq-load 2026-11-29 --layers bronze,silver,gold --execute \
&& uv run fccasr --data "$D" describe --layers bronze,silver,gold --execute \
&& /home/dhk/src/ce-publish/scripts/ce-run --heavy --note "launch bq-load ULS" -- \
     env DATA="$D" SNAPSHOT=2026-11-29 ./publish-uls.sh --include-public --execute
```

`publish-uls.sh --execute` loads ULS gold, then runs `views --beams --execute` (PR 77's
guarded views), then `retention --check`. If it stopped before the views, rebuild
them once the ULS gold load has finished.

**STOP: needs DHK's yes.** Only if the views did not run above. This replaces
`v_tower_map`, `v_beam_wedge` and `v_microwave_path` in `fcc_wireless`.

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
uv run fccasr --data "$D" views --beams --execute
```

Then check BigQuery matches the local files. This only reads counts:

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
uv run python checks/lockstep.py --parquet "$D/gold" --parquet "$D/uls/gold" --dataset fcc_wireless
uv run python checks/lockstep.py --parquet "$D/silver" --parquet "$D/uls/silver" --dataset fcc_wireless_silver
```

`lockstep.py` compares whole tables only: gold and cumulative silver. It skips
per-snapshot partition files, because BigQuery counts every snapshot's partition.
It exits non-zero and says `NOT IN LOCK STEP` on any difference.

## 8. Publish the map

`--data` goes **before** `publish`. After it, the command looks for gold inside the
repo and fails.

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
uv run fccasr --data "$D" publish
```

Check the dry run shows snapshot 2026-11-29 and counts close to last time
(160,759 structures, 259,790 antennas, 150,690 paths at gh-pages cb57f45). #61 may
lower the antenna and path counts a little, because it nulls out-of-range
coordinates.

**STOP: needs DHK's yes.** This replaces the public map at fcc-wireless.dhk.io.

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
uv run fccasr --data "$D" publish --execute
```

## 9. Hugging Face: restage

`fccasr hf-stage` (PR 76) replaces `stage_gold.py`. It copies the gold files into
`data/asr/` and `data/uls/` and writes the card. It leaves out any table with no
rows (#65): `fact_registration_change` is empty, and BigQuery keeps it with its
schema. It refuses to stage if gold could expose a person. It uploads nothing.

PR 76 also shares the card's text with the BigQuery descriptions. So `datasets`,
`describe --layers gold` and `uls-describe --layers gold` must have run after the
ULS rebuild and before staging. Steps 6 and 7 already did this, with no rerun
needed:
- `datasets` dry run (step 6), then `--execute` (step 7);
- `describe --layers bronze,silver,gold` dry run, then `--execute`, which includes gold;
- `uls-describe --layers bronze,silver,gold`, run inside `publish-uls.sh --include-public`
  dry run, then `--execute`. That covers gold and PR 79's height descriptions in all
  three layers.

If PR 76 or PR 79 changed after step 7 ran, run those three again, dry run first,
before staging.

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
export STAGE=/home/dhk/data/hf-stage/$(date -u +%Y%m%dT%H%MZ)
uv run fccasr --data "$D" hf-stage --out "$STAGE" --repo davehk/fcc-wireless-towers-and-links
uv run python checks/lockstep.py --parquet "$STAGE/data" --dataset fcc_wireless
echo "staged in $STAGE"
```

`hf-stage` prints each table's rows and size, and says which tables it left out and
why. The lock-step line must say every staged table matches `fcc_wireless`.

**PLACEHOLDER (#66):** `hf-stage --manifest <file>` ships the release manifest beside
the card, once #66 writes one.

## 10. Hugging Face: upload, private

**STOP: needs DHK's yes.** This uploads to the private repo. It does not make it public.

```bash
export STAGE=/home/dhk/data/hf-stage/<the folder step 9 printed>
uvx --from huggingface_hub hf upload davehk/fcc-wireless-towers-and-links "$STAGE" . \
  --repo-type dataset --delete "data/**" \
  --commit-message "Gold, ASR and ULS snapshot 2026-11-29: launch rebuild"
```

`--delete "data/**"` removes repo files under `data/` that are not in the staging
folder, so the empty `fact_registration_change.parquet` from the first upload goes.
Files being uploaded are kept. The command prints the new commit.

## 11. Hugging Face: move the snapshot tag

**STOP: needs DHK's yes.** `snapshot-2026-11-29` points at 522c359, the first upload.
This moves it to the new commit. Moving it is fine while the repo is private and
nobody has pinned it. After the repo goes public, add a new tag instead of moving
this one.

```bash
uvx --from huggingface_hub hf repos tag delete davehk/fcc-wireless-towers-and-links \
  snapshot-2026-11-29 --repo-type dataset --yes \
&& uvx --from huggingface_hub hf repos tag create davehk/fcc-wireless-towers-and-links \
  snapshot-2026-11-29 --repo-type dataset --revision main \
  -m "FCC ASR and ULS snapshot 2026-11-29, launch rebuild"
```

`--revision main` is right only if nothing else was pushed after step 10. Otherwise
pass the commit that step 10 printed.

## 12. Final lock-step check: BigQuery against what Hugging Face serves

This downloads the tagged revision and compares its Parquet row counts with
`fcc_wireless`, table by table. It also prints whether the repo is still private.

```bash
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
export CHECK=/home/dhk/data/hf-check/$(date -u +%Y%m%dT%H%MZ)
uvx --from huggingface_hub hf download davehk/fcc-wireless-towers-and-links \
  --repo-type dataset --revision snapshot-2026-11-29 --include "data/**" --local-dir "$CHECK"
uv run python checks/lockstep.py --parquet "$CHECK/data" --dataset fcc_wireless
uv run --with huggingface_hub python -c "from huggingface_hub import HfApi; \
i = HfApi().dataset_info('davehk/fcc-wireless-towers-and-links', revision='snapshot-2026-11-29'); \
print('private:', i.private, 'sha:', i.sha, 'files:', len(i.siblings))"
```

Every table should say `ok`, and `private: True`.

**PLACEHOLDER (#66):** once the parity gate lands, it replaces this step and step 7's
check, and gates the publish and upload steps.

## 13. Delete the legacy `fcc_asr*` datasets

DHK said yes to this on 2026-12-06 at 22:13Z. Run it only after step 12 says every
table is `ok`.

**Can it be undone?** Yes, for a limited time. Google says
[you can restore a deleted dataset](https://docs.cloud.google.com/bigquery/docs/restore-deleted-datasets)
"within your time travel window" with `UNDROP SCHEMA`. That window
[is seven days by default](https://docs.cloud.google.com/bigquery/docs/time-travel)
and can be set between two and seven. After the window there are seven more days
of fail-safe, but only Cloud Customer Care can open that. After those, the data is
gone. Three catches, from the same pages:
- Only the most recent dataset with a given ID can be restored. Creating a new
  `fcc_asr` would make the old one unrecoverable.
- Authorized views and routines need re-authorizing after a restore.
- A restored dataset can't be deleted again for seven days.

To restore one within the window:

```bash
bq --project_id=computational-experiments query --use_legacy_sql=false \
  "UNDROP SCHEMA fcc_asr OPTIONS (location = 'US')"
```

### Pre-check (read-only)

1. Each old dataset's time travel window. A result of `default` means 168 hours
   (seven days).
2. Every table and view in the old datasets, with row counts, beside its
   counterpart in the new dataset. Row counts are expected to differ, because the
   new datasets were just reloaded with the launch fixes. What matters is that no
   row says `MISSING IN NEW`.
3. Any view outside the old datasets whose SQL mentions `fcc_asr`. This should
   return no rows.

```bash
for ds in fcc_asr fcc_asr_silver fcc_asr_bronze; do
  echo "$ds time travel hours: $(bq --format=json show computational-experiments:$ds | jq -r '.maxTimeTravelHours // "default"')"
done

bq --project_id=computational-experiments query --use_legacy_sql=false --format=pretty --max_rows=1000 '
with old as (
  select "fcc_asr" as old_ds, "fcc_wireless" as new_ds, table_id, type, row_count
    from `computational-experiments.fcc_asr.__TABLES__`
  union all select "fcc_asr_silver", "fcc_wireless_silver", table_id, type, row_count
    from `computational-experiments.fcc_asr_silver.__TABLES__`
  union all select "fcc_asr_bronze", "fcc_wireless_bronze", table_id, type, row_count
    from `computational-experiments.fcc_asr_bronze.__TABLES__`),
new as (
  select "fcc_wireless" as ds, table_id, row_count from `computational-experiments.fcc_wireless.__TABLES__`
  union all select "fcc_wireless_silver", table_id, row_count from `computational-experiments.fcc_wireless_silver.__TABLES__`
  union all select "fcc_wireless_bronze", table_id, row_count from `computational-experiments.fcc_wireless_bronze.__TABLES__`)
select o.old_ds, o.table_id, if(o.type = 2, "view", "table") as kind,
       o.row_count as old_rows, n.row_count as new_rows,
       if(n.table_id is null, "MISSING IN NEW", "ok") as status
from old o left join new n on n.ds = o.new_ds and n.table_id = o.table_id
order by status, o.old_ds, o.table_id'

bq --project_id=computational-experiments query --use_legacy_sql=false --format=pretty '
select table_schema, table_name
from `computational-experiments.region-us.INFORMATION_SCHEMA.VIEWS`
where table_schema not like "fcc_asr%" and view_definition like "%fcc_asr%"'
```

`__TABLES__` shows `row_count` 0 for views, so read `kind` beside it. The last query
covers every dataset in the project's US region. It can't see a Looker Studio report
or a saved query that names `fcc_asr` directly. If any exists, it breaks when the
datasets go.

### Delete

**STOP: needs DHK's yes,** and every row in the pre-check `ok`. This deletes the three
old datasets and every table and view in them. It can be undone only as described
above.

```bash
bq rm -r -f -d computational-experiments:fcc_asr
bq rm -r -f -d computational-experiments:fcc_asr_silver
bq rm -r -f -d computational-experiments:fcc_asr_bronze
bq ls --project_id=computational-experiments
```

The last line should list `fcc_wireless`, `fcc_wireless_silver` and
`fcc_wireless_bronze`, and no `fcc_asr*`.

## Not in this runbook

These are separate yeses: making the Hugging Face repo public, and #70 (Hub viewer, Croissant, and a query from a second
identity, right after going public).

To see what ran: `/home/dhk/src/ce-publish/scripts/ce-run --tail 20`.
