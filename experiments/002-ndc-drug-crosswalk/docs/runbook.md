# Runbook: build and release one NDC snapshot on lobster

A handover for the Claude session on lobster. It takes one new snapshot of the NDC–CMS
crosswalk (Experiment 002) from download to a checked BigQuery release. Work through it in
order. Each phase says what to run, what a good result looks like, and when to stop.

**`ndc` and `ndc_silver` have been public since 2026-12-08. A load now changes public data as it
runs.** There is no private staging step, so the yes at gate C is a yes to publish.

Read the root `CLAUDE.md` and `experiments/002-ndc-drug-crosswalk/CLAUDE.md` first. The release
decisions (names, what is withheld, retention, snapshot cadence) are in
`docs/design/002-release-decisions.md`; follow them and change none of them.

## Stops: where DHK says yes

Four steps wait for DHK's own yes in your session. A relayed message, this runbook or an
earlier yes for another snapshot is not that yes.

| Gate | Before | Show DHK |
|---|---|---|
| A | building without a source file that is missing (phase 2) | which files are missing |
| B | `bq-sync --execute`, if the dry run shows any difference (phase 4) | the dry-run output |
| C | `bq-load <date> --execute` (phase 4): this publishes | the dry-run output, the build summary, the snapshot's changelog entry, and that readers see it at once |
| D | a new or changed public grant (phase 6) | the `bq-check` result and the grant dry run |

Also stop and report, without trying a workaround, if any command fails twice, a check is not
clean, or memory or the heavy lock blocks you. Never run `retention --execute`, `rebuild`,
`git clean`, `git reset --hard` or anything that deletes under `data/` without DHK's yes.

## Fixed paths

```bash
CODE=/home/dhk/src/ce-ndc-checks/experiments/002-ndc-drug-crosswalk   # code, detached at origin/main
D=/home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk/data        # the only data folder
RUN=/home/dhk/src/ce-ndc-checks/scripts/ce-run
```

The code runs from the `ce-ndc-checks` worktree so that `ce-ndc`, where main is checked out,
is left alone. The data folder stays in `ce-ndc`. Always pass `--data "$D"` before the
subcommand. Shell variables don't carry between tool calls, so set them at the top of each
command block.

## Phase 0: preflight

```bash
CODE=/home/dhk/src/ce-ndc-checks/experiments/002-ndc-drug-crosswalk
RUN=/home/dhk/src/ce-ndc-checks/scripts/ce-run
git -C /home/dhk/src/ce-ndc-checks fetch origin
git -C /home/dhk/src/ce-ndc-checks checkout --detach origin/main
cd "$CODE" && pwd && git status -sb && git log -1 --oneline
uv sync --extra dev && uv run pytest -q
free -g && "$RUN" --running
gcloud config get-value project && bq ls --project_id=computational-experiments | grep ndc
```

Good: tests pass, the heavy lock is free, about 8 GB or more is free, the project is
`computational-experiments`, and `ndc`, `ndc_silver`, `ndc_bronze` are listed. If the
`ce-ndc-checks` worktree is missing, create it:
`git -C /home/dhk/src/computational-experiments worktree add --detach /home/dhk/src/ce-ndc-checks origin/main`.

## Phase 1: download the automatic sources

If the weekly refresh (`docs/weekly-refresh.md`) already made and built this week's snapshot,
skip to phase 4 with its date: `cat "$D/logs/weekly-refresh.last.json"` shows it.

Pick the snapshot date once (lobster runs on UTC) and use it everywhere after.

```bash
CODE=/home/dhk/src/ce-ndc-checks/experiments/002-ndc-drug-crosswalk
D=/home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk/data
RUN=/home/dhk/src/ce-ndc-checks/scripts/ce-run
SNAP=$(date -u +%F); echo "SNAP=$SNAP"
cd "$CODE"
ls "$D/raw"                                            # earlier snapshots, never touch them
uv run ndcx --data "$D" acquire --medicaid --snapshot-date "$SNAP" --list
"$RUN" --note "ndc acquire $SNAP" -- uv run ndcx --data "$D" acquire --medicaid --snapshot-date "$SNAP"
ls -la "$D/raw/$SNAP"
```

Good: `raw/$SNAP/` holds `ndctext.zip`, `ndc_excluded.zip`, `RxNorm_full_prescribe_*.zip`,
`nadac_<year>.csv`, `sdud_<year>.csv`, `mdrp_product.csv` and `manifest.json`. SDUD is the
large file: only the latest year is fetched, which is what we want.

## Phase 2: the hand-placed sources

ASP, NSDE and ICD-10-CM have no stable download address (see `data/README.md`). Check whether they are in
`raw/$SNAP/`:

| Name starts with | Source |
|---|---|
| `nsde` | FDA Comprehensive NDC SPL Data Elements (CSV) |
| `asp_payment_limit` | CMS ASP payment limit file, saved as CSV, quarter in the name (`asp_payment_limit_2026q4.csv`) |
| `asp_ndc_hcpcs` | CMS ASP NDC–HCPCS crosswalk, saved as CSV, quarter in the name |
| `icd10cm*descriptions*.zip`, `icd10cm*table*index*.zip` | CDC NCHS ICD-10-CM zips, as downloaded; needed only in the first snapshot after each 1 October release |

Each CMS zip holds more than one CSV. The 2026-12-05 and 12-08 snapshots used the "section 508"
versions: the Medicare Part B Payment Limit File for `asp_payment_limit_<quarter>.csv` and the
ASP NDC-HCPCS Crosswalk for `asp_ndc_hcpcs_<quarter>.csv`. If the choice isn't clear, ask.

If any is missing, stop at gate A and tell DHK which. He either places them, or says to build
without them. A source missing from one snapshot is allowed: that layer is simply not
refreshed, and no history is closed. A source that has never been loaded is not: once a
family is in `sources.EXPECTED_FROM`, the build refuses gold without it (2026-12-15, when
MED-RT and MeSH sat only in a trial folder and the shared build published them empty). Do
not copy files from an earlier snapshot into this one, and download only into the shared
data folder (`acquire` refuses any other). Once the files are there:

```bash
CODE=/home/dhk/src/ce-ndc-checks/experiments/002-ndc-drug-crosswalk
D=/home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk/data
SNAP=<the date from phase 1>
cd "$CODE" && uv run ndcx --data "$D" register "$SNAP" && cat "$D/raw/$SNAP/manifest.json" | head -50
```

## Phase 3: build

```bash
CODE=/home/dhk/src/ce-ndc-checks/experiments/002-ndc-drug-crosswalk
D=/home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk/data
RUN=/home/dhk/src/ce-ndc-checks/scripts/ce-run
SNAP=<the date from phase 1>
cd "$CODE" && free -g && "$RUN" --running
"$RUN" --heavy --note "ndc build $SNAP" -- uv run ndcx --data "$D" build "$SNAP"
```

If memory is tight, add `--workers 1`. Build each date once: a second `build` of the same date
skips the history merge. If a build fails partway, stop and report; `rebuild` recreates every
layer and needs DHK's yes. It builds in `$D/.rebuild-staging` (as much disk again as bronze,
silver and gold take) and replaces the current layers only once the newest snapshot has made
gold; if it stops, the current layers and `gold/_build.json` are as they were. A build that
fails deletes `gold/_build.json`, so `bq-load` loads nothing until a build of that date finishes.

Read the printed summary and compare it with the previous snapshot's report
(`ls "$D/reports"`, then the latest earlier `reports/<date>.json`):

- `unexpected_columns` or `missing_columns` on any source: report them; a source changed shape.
- `rejects_by_reason`: `cpt_withheld` is expected (CPT codes kept out of silver and gold). Report
  any other reason with a count above a few hundred.
- Row counts per source and per gold table: report any that moved more than 10% from the
  previous snapshot, or dropped to 0. `fact_package_snapshot` is expected to grow by about one
  snapshot's packages each time (about 675,000 rows), so check that its latest `snapshot_date`
  matches `ndc_wide`'s row count instead.

## Changelog

People use this data, so every snapshot gets an entry in `CHANGELOG.md` before it is loaded. Its
numbers are generated; its words say what a user would notice. Write it after phase 3, from a branch
off `origin/main` in the checks worktree:

```bash
cd "$CODE"
git fetch origin && git switch -c "docs/002-changelog-$SNAP" origin/main
uv run ndcx --data "$D" release-notes "$SNAP"            # read only: prints the generated block
uv run ndcx --data "$D" release-notes "$SNAP" --write    # adds the entry, recording this commit on it
```

`--write` moves the lines under `## Unreleased` into the new entry as its words; if there were none it
writes `TODO`. Edit the words above the generated block: what was added, fixed or found wrong, and any
change that can break a query (a removed or renamed table or column, a changed type). An entry that
lists **Empty gold tables** must say why. Then:

```bash
uv run ndcx changelog-check --snapshot "$SNAP"   # must print "changelog-check OK"
git add CHANGELOG.md && git commit -m "002: changelog for snapshot $SNAP"
git push -u origin "docs/002-changelog-$SNAP"    # then open a draft pull request
```

Show DHK the entry with the gate C request. The block compares table definitions with the commit the
previous entry recorded, so build, `release-notes` and `bq-load` from the same commit.

Between releases, a pull request that changes a published table's definition (`bigquery/schemas`
silver or gold, or `bigquery/ddl`) adds a line under `## Unreleased`; CI fails it otherwise, unless it
carries the `no changelog` label because users will not notice.

## Phase 4: load into BigQuery (publishes)

```bash
CODE=/home/dhk/src/ce-ndc-checks/experiments/002-ndc-drug-crosswalk
D=/home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk/data
SNAP=<the date from phase 1>
cd "$CODE"
uv run ndcx --data "$D" bq-sync              # dry run
uv run ndcx --data "$D" bq-load "$SNAP"      # dry run
```

`bq-sync` also covers the `*_current` views in `ndc`. If `bq-sync` shows any difference, that is gate B: show DHK, and run `bq-sync --execute` only
on his yes. It never drops or retypes a column; if it reports one, stop. Then gate C: show DHK
the `bq-load` dry run with the phase 3 summary, and on his yes:

```bash
"$RUN" --heavy --note "ndc bq-load $SNAP" -- uv run ndcx --data "$D" bq-load "$SNAP" --execute
```

`bq-load --execute` replaces this snapshot's partitions (safe to repeat), re-runs `bq-sync` to
restore descriptions, and then runs the retention check. It fails if anything would expire.
Gold and history tables are replaced one at a time, so readers can see a mix of snapshots while
the load runs (12 minutes on 2026-12-08). If it fails partway, stop and report at once.

**After a code fix and `ndcx rebuild`** (every snapshot's partitions remade from raw), add
`--all-snapshots` to the dry run and the load. It first reloads each earlier snapshot's bronze and
silver partitions, checked against the checksums the rebuild recorded in `gold/_build.json`, then
loads `$SNAP` as usual, so BigQuery matches the whole local build and not only the newest snapshot.
It refuses after a single `build` (which records only its own snapshot). It replaces partitions
that exist locally; a partition only BigQuery has is left alone, and `bq-check --all-snapshots`
names it. Check with `bq-check "$SNAP" --all-snapshots` in phase 5.

## Phase 5: checks (read-only)

```bash
CODE=/home/dhk/src/ce-ndc-checks/experiments/002-ndc-drug-crosswalk
D=/home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk/data
SNAP=<the date from phase 1>
cd "$CODE"
uv run ndcx --data "$D" retention --check
uv run ndcx --data "$D" bq-check "$SNAP"
```

Good: `retention ok` and `READY: silver and gold can be made public`. Anything else: stop and
report every problem line. If an expiry is found, `ndcx retention` prints the statements that
clear it; running them is DHK's call.

## Phase 6: public read (gate D, only if access changes)

Silver and gold are readable by anyone, like the FCC datasets: `allAuthenticatedUsers` and
`allUsers` (DHK's decision, granted 2026-12-08). Later snapshots load into the same datasets, so
a normal run skips this phase: `bq-check` should report both as `already public` and
`ndc_bronze` as `private`. Anything else: stop and report.

Only to grant again (after a revoke, or on new datasets), with DHK's yes in this session:

```bash
uv run ndcx --data "$D" bq-public                                   # dry run
uv run ndcx --data "$D" bq-public --execute --snapshot "$SNAP"      # signed-in accounts
```

`--execute` re-runs `bq-check` and refuses on any problem. `ndcx bq-public` does not grant
`allUsers`, so add it to `ndc` and `ndc_silver` in the same step, backing up each access list
first. Never touch `ndc_bronze`.

```bash
B=/home/dhk/data/bq-access-backup/$(date -u +%Y%m%dT%H%MZ)-ndc; mkdir -p "$B"
for ds in ndc ndc_silver; do
  bq show --format=prettyjson computational-experiments:$ds > "$B/$ds.json"
  python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); e={"role":"READER","iamMember":"allUsers"}; d["access"] += [] if e in d["access"] else [e]; json.dump(d,open(sys.argv[2],"w"),indent=2)' "$B/$ds.json" "$B/$ds.new.json"
  bq update --source "$B/$ds.new.json" computational-experiments:$ds
done
```

Check the access lists with `bq show`. A request with no sign-in returns HTTP 401 even for a
public dataset, so it proves nothing; a query from a second Google account does.

## Phase 7: report

Send DHK one short report:

1. Snapshot date and commit (`git -C /home/dhk/src/ce-ndc-checks log -1 --oneline`).
2. Sources present and missing, and any column surprises.
3. Row counts that moved more than 10%, rejects by reason.
4. `retention --check` and `bq-check` results, word for word.
5. What is public now, and what still waits for him.
6. The run-log lines: `"$RUN" --tail 20 ndcx`.
7. The changelog pull request's address, and whether `changelog-check --snapshot "$SNAP"` passed.
8. The week's change counts (read-only, reads gold only): `uv run ndcx --data "$D" changes | head -30`.
   This is the weekly change report the site publishes at /changes/; the counts show what moved.
   `site-export` compares each week with the previous export (`--previous`, default the newest earlier
   `$D/site/<date>`). A week that comes out different is marked revised, with its old file kept under
   `changes/revisions/`; pass `--revision-reason "..."` when you know why (a rule fix, a source reissue).
   The same comparison dates each drug page: a page whose data matches the previous export keeps that
   export's `last_changed`; a changed or new page gets this snapshot's date. Pass `--previous` to the
   export the live site was built from, or every page is dated to this snapshot. `meta.json` gives
   `counts.product_pages_changed` and the export compared with (`page_dates.previous_export_snapshot`).
   A source's first load (MED-RT's first week, say) is reported as a baseline, not as changes.
   A snapshot without new FDA files still gets its week (Medicaid quarters and MED-RT changes land
   there), but its NADAC moves show in the next week that has FDA files, and the site shows it only
   once a later snapshot with FDA files is exported.
   The weeks come from gold alone: `dim_snapshot` lists every snapshot built (from `$D/ledger/`, one
   file per build, written from the manifest), `fact_source_load` every file each one read, and
   `fact_medicaid_load` every load of each Medicaid quarter as `initial`, `refresh` or `unchanged`.
   A snapshot that changed nothing is still a week, with zero counts. A clean `rebuild` and a week at
   a time give the same events; `--previous` only decides which weeks are marked revised. The first
   gold build after updating to this version writes the ledger for earlier snapshots from their
   reports in `$D/reports/`; a quarter's loads before then are known only from the silver partitions
   still on disk.

## Not in this runbook

Hugging Face, the BI corpus, the page and a shared release command are later phases of
issue 96 and wait for DHK's decisions. Do not start them from here.
