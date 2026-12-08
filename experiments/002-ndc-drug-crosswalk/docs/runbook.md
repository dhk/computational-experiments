# Runbook: build and release one NDC snapshot on lobster

A handover for the Claude session on lobster. It takes one new snapshot of the NDC–CMS
crosswalk (Experiment 002) from download to a checked BigQuery release. Work through it in
order. Each phase says what to run, what a good result looks like, and when to stop.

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
| C | `bq-load <date> --execute` (phase 4) | the dry-run output and the build summary |
| D | any public grant (phase 6) | the `bq-check` result and the grant dry run |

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

ASP and NSDE have no stable download address (see `data/README.md`). Check whether they are in
`raw/$SNAP/`:

| Name starts with | Source |
|---|---|
| `nsde` | FDA Comprehensive NDC SPL Data Elements (CSV) |
| `asp_payment_limit` | CMS ASP payment limit file, saved as CSV, quarter in the name (`asp_payment_limit_2026q4.csv`) |
| `asp_ndc_hcpcs` | CMS ASP NDC–HCPCS crosswalk, saved as CSV, quarter in the name |

If any is missing, stop at gate A and tell DHK which. He either places them, or says to build
without them. A missing source is allowed: that layer is simply not refreshed, and no history
is closed. Do not copy files from an earlier snapshot into this one. Once the files are there:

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
skips the history merge. If a build fails partway, stop and report; `rebuild` deletes and
recreates every layer and needs DHK's yes.

Read the printed summary and compare it with the previous snapshot's report
(`ls "$D/reports"`, then the latest earlier `reports/<date>.json`):

- `unexpected_columns` or `missing_columns` on any source: report them; a source changed shape.
- `rejects_by_reason`: `cpt_withheld` is expected (CPT codes kept out of silver and gold). Report
  any other reason with a count above a few hundred.
- Row counts per source and per gold table: report any that moved more than 10% from the
  previous snapshot, or dropped to 0.

## Phase 4: load into BigQuery (still private)

```bash
CODE=/home/dhk/src/ce-ndc-checks/experiments/002-ndc-drug-crosswalk
D=/home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk/data
SNAP=<the date from phase 1>
cd "$CODE"
uv run ndcx --data "$D" bq-sync              # dry run
uv run ndcx --data "$D" bq-load "$SNAP"      # dry run
```

If `bq-sync` shows any difference, that is gate B: show DHK, and run `bq-sync --execute` only
on his yes. It never drops or retypes a column; if it reports one, stop. Then gate C: show DHK
the `bq-load` dry run with the phase 3 summary, and on his yes:

```bash
"$RUN" --heavy --note "ndc bq-load $SNAP" -- uv run ndcx --data "$D" bq-load "$SNAP" --execute
```

`bq-load --execute` replaces this snapshot's partitions (safe to repeat), re-runs `bq-sync` to
restore descriptions, and then runs the retention check. It fails if anything would expire.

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

## Phase 6: public read (gate D)

Show DHK the `bq-check` result and the grant dry run, and ask for his yes to the grant.
DHK decided on 2026-12-08 that silver and gold are readable by anyone, like the FCC datasets:
signed-in Google accounts (`allAuthenticatedUsers`) and `allUsers`. `ndcx bq-public` grants
signed-in accounts only, so `allUsers` is added by hand as below. The audience is decided;
the grant itself still waits for DHK's yes in this session.

```bash
uv run ndcx --data "$D" bq-public                                   # dry run
uv run ndcx --data "$D" bq-public --execute --snapshot "$SNAP"      # only on DHK's yes
```

`--execute` re-runs `bq-check` and refuses on any problem. In the same step, also add
`allUsers` as a reader on `ndc_silver` and `ndc` the way you did for FCC: back up each access
list first (`bq show --format=prettyjson computational-experiments:ndc > <backup file>`), then
add the entry. Never touch `ndc_bronze`. Once a snapshot is public, later snapshots load into the
same public datasets, so gate D is needed only for the first public release or a change in who
can read.

## Phase 7: report

Send DHK one short report:

1. Snapshot date and commit (`git -C /home/dhk/src/ce-ndc-checks log -1 --oneline`).
2. Sources present and missing, and any column surprises.
3. Row counts that moved more than 10%, rejects by reason.
4. `retention --check` and `bq-check` results, word for word.
5. What is public now, and what still waits for him.
6. The run-log lines: `"$RUN" --tail 20 ndcx`.

## Not in this runbook

Hugging Face, the BI corpus, the page and a shared release command are later phases of
issue 96 and wait for DHK's decisions. Do not start them from here.
