# Launch runbook: one rebuild, reload, publish and Hugging Face restage

Draft, 2026-12-06. Run this once, on lobster, after every launch-blocker PR has
merged. Each block is meant to be pasted whole into a terminal. Each block starts
by setting `D` and changing to the experiment folder, so it works on its own too.

**`STOP`** marks a step that needs DHK's yes before it runs: every `--execute` that changes
something, the Hugging Face upload, the tag move and the legacy delete. `parity --execute`
only reads, but a failed parity is a STOP too. Everything before a STOP only reads, builds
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
| #61, #69 | null out-of-range ULS coordinates; anomaly flags | PR 79, open (ae8918a) |
| #66 | release manifest and parity gate | PR 81, open (faa87a4) |
| #64 | contact-shaped strings: blank confirmed fields, after the private review in step 4 | not yet open |
| this runbook | `checks/sanity.py`, `checks/contact_scan.py` | this PR |

### Merge order

Merge in this order. It needs one rebase, of PR 81, for two small keep-both conflicts.

1. **PR 77, PR 79, PR 76, PR 78**, in any order. None of the four conflicts with another
   or with `main`.
2. **PR 81, rebased on `main` after PR 76 and PR 78.** PR 81 resolves both conflicts:
   - `src/fccasr/cli.py`, with PR 78. Keep both. In `bq-load`, PR 81's
     `_release_gate(args, "asr", layers)` goes before the load and PR 78's
     `_check_retention(args)` stays after it, and PR 78's `retention` and `legacy`
     branches stay. In `uls-bq-load`, keep PR 81's gate and PR 78's comment that the
     retention check runs at the end of `publish-uls.sh`. Keep all three helpers:
     `_check_retention`, `_release_gate` and `_release`.
   - `CLAUDE.md`, with PR 76. Keep PR 81's release-manifest bullet and PR 76's
     `hf-stage` and prose bullets. Merge the two "Silver goes public" sentences into one
     that names the `hf-stage` command, adds `--manifest`, and keeps "only after the
     rebuild checks pass and DHK says go".
   - While rebasing, PR 81's `release-stage` help text still says "the folder
     stage_gold.py wrote". After PR 76 that folder comes from `hf-stage`.
3. **This PR (80), last.** It touches only `docs/launch-runbook.md`, `checks/` and
   `tests/test_checks.py`, and it describes commands from all five.

Merging PR 81 earlier just moves the same two conflicts onto PR 78 and PR 76, which
means two rebases instead of one. This order was checked with `git merge-tree` against
each PR's head commit listed above: items 1 and 3 merge cleanly, and item 2 conflicts
only in those two files.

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

## 5. Write the release manifest (PR 81, #66)

One manifest per snapshot is the record both destinations are checked against. It
holds the FCC archives, the commit that built the data, and for every public silver
and gold table its file SHA-256, row count, schema and a row fingerprint. It is written
from the rebuilt files, so it comes after step 4 and **before** any BigQuery load:
`bq-load --execute` and `uls-bq-load --execute` refuse silver and gold files that don't
match it. It writes one local file under `$D` and touches nothing else.

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
uv run fccasr --data "$D" release 2026-11-29
uv run fccasr --data "$D" parity 2026-11-29 --no-bigquery --no-hf
```

`release` writes `$D/release/2026-11-29/release-manifest.json`, prints its SHA-256
and lists the gold tables left off Hugging Face because they have no rows
(`fact_registration_change`, #65). The `parity` line checks only the local files
against the manifest and should end `parity OK`.

If anything is rebuilt after this, run `release 2026-11-29 --force`, then every step
from here again. A manifest that no longer matches the files blocks the loads.

## 6. BigQuery: clear expirations and check the legacy datasets are private (PR 78)

This has to run **before** any BigQuery load. After PR 78, `bq-load --execute` and
`publish-uls.sh --execute` end with `retention --check`. A load run first would
finish and then fail at that check.

Dry run. It lists every table, partition and dataset-default expiration on the three
`fcc_wireless*` datasets and prints the `ALTER`s that clear them. `legacy` (dry run
only) reads the `fcc_asr*` access lists and exits 1 if any is still public. Its
`--execute`, which only writes a "SUPERSEDED" description, is left out: step 15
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

Each dataset should show a non-zero `tables_with_partition`. Run it again after step 8.

## 7. BigQuery: dry run

Every command prints the `bq` commands it would run, and runs nothing.

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
uv run fccasr --data "$D" datasets
uv run fccasr --data "$D" ddl --apply
uv run fccasr --data "$D" bq-load 2026-11-29 --layers bronze,silver,gold
uv run fccasr --data "$D" describe --layers bronze,silver,gold
DATA="$D" SNAPSHOT=2026-11-29 ./publish-uls.sh --include-public
uv run fccasr --data "$D" release-mark 2026-11-29
```

- `datasets` sets the dataset descriptions and licence line.
- `ddl --apply` creates missing tables only (`CREATE TABLE IF NOT EXISTS`).
- `bq-load` first runs the release check (PR 81) and prints `release check: ...`. On
  a dry run a mismatch prints "would refuse with --execute"; if you see that, go back
  to step 5. It then replaces the 2026-11-29 partition of each per-snapshot table, and
  replaces gold and cumulative silver whole. After each whole-table load it restores
  that table's descriptions.
- `publish-uls.sh --include-public` does the ULS DDL, the bronze, silver and gold
  loads (with the same release check), `uls-describe --layers bronze,silver,gold`
  (PR 79 changes the height descriptions in all three layers), and then
  `views --beams`, which rebuilds `v_tower_map`, `v_beam_wedge` and `v_microwave_path`
  in `fcc_wireless`.
- `release-mark` prints the `bq update` that puts the manifest's SHA-256 in the gold
  and silver dataset descriptions.

Bronze goes to the private `fcc_wireless_bronze`. Only silver and gold are public,
and only they are in the release manifest.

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

## 8. BigQuery: run it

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

**STOP: needs DHK's yes.** Mark the release. `datasets`, `describe`, `uls-describe` and
`publish-uls.sh` rewrite the descriptions that hold the release hash, so this goes after
all of them. If any of them is run again later, run this again after it. It changes
two dataset descriptions and no rows.

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
uv run fccasr --data "$D" release-mark 2026-11-29 --execute
```

Then check BigQuery against the manifest, before anything goes to Hugging Face. This
only reads, but it scans every silver and gold column, so it is billed like a full
read of both datasets:

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
uv run fccasr --data "$D" parity 2026-11-29 --expect-public --execute --no-hf
```

It compares every public table's columns, row count and row fingerprint with the
manifest. It also checks for partition expirations, the release hash in the gold and
silver descriptions, gold and silver readable by `allAuthenticatedUsers`, and bronze
and the legacy `fcc_asr*` datasets not public. It ends `parity OK`, or with
`parity failed: N problem(s)` and exits non-zero. **STOP** on anything but `parity OK`.

This replaces the `checks/lockstep.py` stopgap, which this PR no longer ships. Parity checks
by content, and lockstep checked row counts only.

## 9. Publish the map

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

## 10. Hugging Face: restage

`fccasr hf-stage` (PR 76) replaces `stage_gold.py`. It copies the gold files into
`data/asr/` and `data/uls/` and writes the card. With `--manifest` it ships the
release manifest beside the card and links it there. It leaves out any table with no
rows (#65): `fact_registration_change` is empty, and BigQuery keeps it with its
schema. It refuses to stage if gold could expose a person. It uploads nothing.

PR 76 also shares the card's text with the BigQuery descriptions, so `datasets`,
`describe` and `uls-describe` have to run before staging. Step 8 already ran all
three, gold included. If PR 76 or PR 79 changed after step 8, run them again (dry run
first), then `release-mark 2026-11-29 --execute` and the step 8 parity check again.

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
export STAGE=/home/dhk/data/hf-stage/$(date -u +%Y%m%dT%H%MZ)
uv run fccasr --data "$D" hf-stage --out "$STAGE" --repo davehk/fcc-wireless-towers-and-links \
  --manifest "$D/release/2026-11-29/release-manifest.json" \
&& uv run fccasr --data "$D" release-stage 2026-11-29 "$STAGE"
echo "staged in $STAGE"
```

`hf-stage` prints each table's rows and size, and says which tables it left out and
why. `release-stage` checks every staged Parquet file against the manifest by SHA-256,
refuses on a missing, extra, duplicate or different file, and copies the manifest to
the top of the folder. It should print `... matches release 2026-11-29`.

## 11. Hugging Face: upload, private

**STOP: needs DHK's yes.** This uploads to the private repo. It does not make it public.

```bash
export STAGE=/home/dhk/data/hf-stage/<the folder step 10 printed>
uvx --from huggingface_hub hf upload davehk/fcc-wireless-towers-and-links "$STAGE" . \
  --repo-type dataset --delete "data/**" \
  --commit-message "Gold, ASR and ULS snapshot 2026-11-29: launch rebuild"
```

`--delete "data/**"` removes repo files under `data/` that are not in the staging
folder, so the empty `fact_registration_change.parquet` from the first upload goes.
Parity would otherwise fail on it. Files being uploaded are kept, and
`release-manifest.json` goes to the top of the repo. The command prints the new commit.

## 12. Parity: BigQuery and Hugging Face against the manifest

This only reads. It needs a Hugging Face token for the private repo, from `HF_TOKEN`
or the token saved by `hf auth login`.

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
uv run fccasr --data "$D" parity 2026-11-29 --expect-public --execute
```

It runs the step 8 BigQuery checks again, and checks the Hub's `main`: the manifest at
the top with the same SHA-256, every gold table by the SHA-256 the Hub stores, omitted
tables absent, and no other Parquet file. **STOP** on anything but `parity OK`.

## 13. Hugging Face: move the snapshot tag

**STOP: needs DHK's yes,** and only after step 12 says `parity OK`.
`snapshot-2026-11-29` points at 522c359, the first upload. This moves it to the new
commit. Moving it is fine while the repo is private and nobody has pinned it. After
the repo goes public, add a new tag instead of moving this one.

```bash
uvx --from huggingface_hub hf repos tag delete davehk/fcc-wireless-towers-and-links \
  snapshot-2026-11-29 --repo-type dataset --yes \
&& uvx --from huggingface_hub hf repos tag create davehk/fcc-wireless-towers-and-links \
  snapshot-2026-11-29 --repo-type dataset --revision main \
  -m "FCC ASR and ULS snapshot 2026-11-29, launch rebuild"
```

`--revision main` is right only if nothing else was pushed after step 11. Otherwise
pass the commit that step 11 printed.

## 14. Final parity: what the tag serves

The same check against the tag that people will pin. It also prints whether the repo
is still private. This only reads.

```bash
export D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data
cd /home/dhk/src/ce-publish/experiments/001-spatial-density
uv run fccasr --data "$D" parity 2026-11-29 --expect-public --execute \
  --hf-revision snapshot-2026-11-29
uv run --with huggingface_hub python -c "from huggingface_hub import HfApi; \
i = HfApi().dataset_info('davehk/fcc-wireless-towers-and-links', revision='snapshot-2026-11-29'); \
print('private:', i.private, 'sha:', i.sha, 'files:', len(i.siblings))"
```

It should end `parity OK`, and print `private: True`.

## 15. Delete the legacy `fcc_asr*` datasets

DHK said yes to this on 2026-12-06 at 22:13Z. Run it only after step 14 says
`parity OK`. Parity's legacy check passes whether these datasets are private or gone,
so it can be rerun after the delete.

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

**STOP: needs DHK's yes,** step 14 `parity OK`, and every row in the pre-check `ok`. This deletes the three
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
