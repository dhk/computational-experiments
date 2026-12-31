# CLAUDE.md: Experiment 002 (NDC drug crosswalk)

Read the root `CLAUDE.md` first. This file adds what is specific to `ndcx`.

## What it builds

An NDC-keyed drug dataset from FDA (NDC Directory, NSDE), NLM (RxNorm prescribable),
CMS (NADAC, ASP, Medicaid rebate list, State Drug Utilization Data) and VA MED-RT
(may_treat and may_prevent links from ingredients to MeSH conditions). BigQuery
datasets `ndc_bronze` (private), `ndc_silver` and `ndc` (gold).

## Where to run

- Worktree: `/home/dhk/src/ce-ndc`. main is checked out here, so use a branch or a
  detached `origin/main`, and never check main out anywhere else.
- Data: one shared folder for every 002 worktree,
  `/home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk/data`. Pass it as `--data` or set
  `NDCX_DATA`; `ndcx` has no default, so a worktree's own `data/` is never used by accident.
  The folder carries `.ndcx-data-root.json` (role `shared`), written once with
  `ndcx --data <folder> data-root shared --execute`, which also writes
  `~/.config/ndcx/shared-data.json` with its path and id. A command that needs the shared folder
  checks both, and a second folder cannot be marked shared. Commands that write or publish hold
  `<data>/.ndcx.lock`, so a second one on the same folder is refused until the first finishes.
- Trials: a scratch build goes in a folder marked `trial` (`data-root trial --execute`) whose
  `raw/` is hard-linked from the shared folder. `acquire`, `register`, `bq-load`, `bq-check`,
  `site-export` and `hf-stage` refuse a trial folder, so every download lands in the shared
  folder and nothing is published from a trial. `sample` goes only into a trial folder.
- Set up: `uv sync --extra dev`. Tests: `uv run pytest -q`.

## Pipeline

- `acquire --medicaid` downloads FDA, NLM, MED-RT, MeSH, NADAC, SDUD and the rebate file.
  `acquire --source <family>` (repeatable) downloads only those families. It never replaces
  a file already in the snapshot. Each download is recorded in the manifest as it finishes, so
  after a failure the same command again skips what is recorded (checksum checked) and fetches
  the rest. ASP is placed by hand (`data/README.md`), then `register <date>`.
- Bronze counts a partition only when its file parsed: a member found, a header recognised and
  rows read. Then `data.parquet` gets a `_loaded.json` beside it. A present file that does not
  load leaves no partition and stops the build after bronze (`InvalidSourceError`).
- Expected sources: `sources.EXPECTED_FROM` lists each file family and the first snapshot that
  must have it. `rebuild` first checks raw: at least one snapshot, each table of an expected
  family (both ASP files, say) with a usable file, each zip with its member. It then builds every
  layer in `data/.rebuild-staging` and swaps them in only when the newest snapshot made gold, so a
  failure changes nothing. `build` refuses gold if an expected family was never loaded, and
  `bq-load` and `bq-check` refuse it too. Add a family there once its first snapshot is in the shared folder. Each build report
  lists every family's state (`sources`) and the gold tables whose rows changed (`gold_changes`).
- `build <date>` builds one snapshot. A second build of a date already in history
  skips the history merge, so after a code fix use `rebuild` (no date), which starts
  again from `raw/`.
- Heavy (use `../../scripts/ce-run --heavy`): `build`, `rebuild`. `build --workers 1`
  parses one source at a time when memory is tight.
- SDUD is the large source. Load one recent year and check its size before history.
- Weekly: `scripts/weekly-refresh.sh` (cron, from `/home/dhk/src/ce-ndc-cron`) downloads only the
  sources that changed, builds and checks the snapshot, and stops before BigQuery unless
  `--publish`. NSDE now downloads from FDA's fixed zip; ASP stays by hand. See
  `docs/weekly-refresh.md`. The cron lines run through `../../scripts/ce-alert --parent <NDC task>`, so any
  exit but 0 (2 is `needs-a-look`) adds a Todoist task under the NDC project task.

## BigQuery

- After a change to tables: `bq-sync` (dry run), then `bq-sync --execute`.
- Load: `bq-load <date>`, then `--execute`; it re-runs `bq-sync` afterwards to restore
  descriptions. Per-snapshot partitions load with `--replace`, so reloading is safe.
  Before loading, `bq-load` refuses unless `gold/_build.json` names this snapshot and every file
  it would load still has the checksum recorded there (each build deletes the record first and a
  finished build that made gold writes it last), an expected source that was never loaded, a
  missing history for one, a gold file that is missing, and any whole table whose BigQuery rows an empty local file would replace
  (`--allow-empty <dataset.table>` when that is meant).
- After `rebuild`, `bq-load <date> --all-snapshots` also reloads every earlier snapshot's bronze and
  silver partitions, checked against the checksums the rebuild recorded (`older_partitions` in
  `gold/_build.json`); a single `build` records none, so the flag refuses after one.
  `bq-check <date> --all-snapshots` compares those partitions' row counts too.
- Retention: `retention --check` fails if anything expires; `retention` prints the
  statements that clear it and `--execute` runs them (a change: DHK's yes first).
  `bq-load --execute` runs the check after every load.
- `bq-check <date>` (read-only) is the gate before going public: row counts against the
  local build, no CPT codes in silver or gold, bronze private, nothing expires,
  definitions match.
- Public read: `bq-public` prints the grants for `ndc_silver` and `ndc`; `--execute`
  needs `--snapshot <date>`, runs `bq-check` first and refuses on any problem. It
  still needs DHK's yes in this session. `ndc_bronze` is never public.
- Release decisions (names, withholding, retention, snapshots):
  `docs/design/002-release-decisions.md`. Change them only with DHK.

## Rules for this data

- CPT codes (AMA licensed) must never reach silver or gold; they stay in bronze.
  Before any public step, confirm 0 CPT codes and check `ndc_silver.rejects`.
- RxNorm comes from NLM's Current Prescribable Content only. ATC and USP are excluded.
- MED-RT: only may_treat and may_prevent, RxNorm to MeSH, reach silver and gold. Contraindications
  (CI_with) and every other association stay in bronze. Call them "may treat (VA MED-RT)", never
  approved indications (docs/design/003-medrt-indications.md).
- MeSH: MED-RT gives MeSH concept IDs (M...). Gold maps them to descriptors (D...) from NLM's MeSH
  XML, which outside data keys on (docs/design/004-mesh-descriptors.md). NLM names the files by
  production year and retires a year's address when it moves on. The weekly refresh tries next year,
  then this year, down to the newest year held; if none downloads as a real zip it keeps the last good
  files with a `warnings` line (exit 0), and needs a look only when none is held or, from 1 March, the
  newest held is from an earlier year (`weekly.mesh_check`). `MESH_YEAR` in `sources.py` is only the
  year a hand-run `acquire` fetches (2026).

## Dashboards

- `dashboards/`: the six test-case dashboards (design note 001, section 9). `ndcx dashboards-prep --out
  dashboards/evidence/data` writes their small Parquet files from the pinned Hugging Face
  release (`--source <gold folder>` for a local build); it takes no `--data` and writes nothing to the data
  folder. The Evidence site builds in CI (`exp002-dashboards.yml`); see `dashboards/README.md`. Publishing it
  is DHK's call.
