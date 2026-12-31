# CLAUDE.md: Experiment 001 (FCC ASR and ULS)

Read the root `CLAUDE.md` first. This file adds what is specific to `fccasr`.

## What it builds

FCC Antenna Structure Registration (towers) and ULS licences (antennas, beams,
microwave paths), bronze/silver/gold in DuckDB, loaded to BigQuery datasets
`fcc_wireless_bronze` (private), `fcc_wireless_silver` and `fcc_wireless` (gold), plus the
public site fcc-wireless.dhk.io (site/, on the Namecheap host; the map is its home page). ULS tables carry a `uls_`
prefix. The old `fcc_asr*` datasets are a superseded copy: never load into or read from them.

## Where to run

- Build worktree: `/home/dhk/src/ce-build`. Build a week only with
  `DATA="$D" /home/dhk/src/ce-build/experiments/001-spatial-density/scripts/build-snapshot.sh <date>`:
  it refuses a dirty or branch checkout, detaches at `origin/main` itself, runs `build` then
  `uls-build` through `ce-run --heavy`, and checks both reports record that commit.
- Publish worktree: `/home/dhk/src/ce-publish`. Before any release step, run
  `DATA="$D" /home/dhk/src/ce-publish/experiments/001-spatial-density/scripts/release-checkout.sh <date>`:
  it detaches at the commit both build reports record (and that `snapshot-<date>` points at, if
  the tag exists), so a release publishes from the code that built the data.
- Trial worktrees are throwaway and never build into `$D`; give a trial its own data copy.
- Data: `D=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data`.
  Pass `--data "$D"` on every command, in both worktrees. The `ce-publish` data
  folder holds only README and suppressions.
- Site worktree: `/home/dhk/src/ce-fcc-site-release`, moved only by `scripts/site-release.sh` (detaches at
  `origin/main` itself, like `build-snapshot.sh`). Nobody works in it by hand.
- `scripts/lobster-sync.sh` (detach at `origin/main`) is for work that isn't a release, such as
  a dry run of a new command; for a release, use `release-checkout.sh`.
- Set up: `uv sync --extra dev --extra density`. Tests: `uv run pytest -q` (synthetic, no network).

## Order and heavy jobs

- ASR before ULS: `build <date>` then `uls-build <date>`, because ULS gold reads ASR gold.
- Heavy (use `../../scripts/ce-run --heavy`): `build`, `rebuild`, `uls-build`,
  `uls-rebuild`, `density`.
- `rebuild` and `uls-rebuild` delete bronze, silver and gold under `--data`. On main
  before PR 47 they delete first and look for raw snapshots after, so a wrong
  `--data` wipes layers and builds nothing. Check `ls "$D/raw" "$D/uls/raw"` first.
- Raw snapshots: `$D/raw/<date>/` (ASR) and `$D/uls/raw/<date>/` (ULS). Never touch them.
- A failed `uls-build <date>` leaves the five ULS history files as they were (each new
  file is staged and all swap in together). Rerunning it is safe: a history that already
  has the snapshot skips it. Before the split merge (December 2026) a failure could leave
  some histories a week ahead; rerunning the same date still finishes the rest.
- Every `build` and `uls-build` records its memory beside its report: `$D/reports/<date>.memory-steps.tsv`
  and `$D/uls/reports/<date>.memory-steps.tsv` (each step's peak RSS, DuckDB memory and spill), the
  0.25 s samples in `<date>.memory.tsv`, and the peaks in the report JSON under `memory`. Read
  these when a build is slow or runs out of memory (src/fccasr/memtrace.py). `FCCASR_MEMTRACE=off`
  turns it off; `FCCASR_DUCKDB_MEMORY_LIMIT=2GB` caps every DuckDB connection for a test run.

## Weekly delta

- `build` and `uls-build` write the week-over-week changes into gold: `fact_registration_change`
  (structures: insert, delete, relocate, status, owner and height changes) and `uls_fact_change`
  (licence, location, antenna, frequency and path records: insert, delete, update with
  `changed_fields`). Both compare consecutive snapshots in the SCD2 histories, so they are empty
  until two snapshots are built in order.
- `uv run fccasr --data "$D" delta [<date>]` counts one week's changes from those files (default:
  the latest). Read-only and light.

## Publishing and BigQuery

- `uls-ddl --apply`, `bq-load`, `uls-bq-load`, `describe`, `uls-describe`, `views`,
  `density-bq` all print first; add `--execute` only after showing the dry run.
- Nothing in the datasets may expire (issue #60): `retention` lists and clears any
  expiration (`--execute`), and `bq-load --execute` / `publish-uls.sh --execute` fail if one is set.
- `publish-uls.sh` wraps the ULS load: `DATA="$D" SNAPSHOT=<date> ./publish-uls.sh`
  (dry run), then `--execute`. It loads bronze only unless given `--include-public`.
- `fccasr publish --execute` replaces the old map on `gh-pages`, which nothing serves since the site moved
  to the Namecheap host (2026-12-27). Ask DHK first; it is not part of the weekly release.
- Release manifest (#66): after `build` and `uls-build`, `fccasr --data "$D" release <date>` writes
  `$D/release/<date>/release-manifest.json`. `bq-load` and `uls-bq-load --execute` refuse silver and gold
  loads that don't match it; `release-stage <date> <stage>` checks the Hugging Face stage and copies the
  manifest in; `release-mark` puts its hash in the dataset descriptions; `parity <date> --execute`
  (read-only queries) must pass before either destination is called released. Reloading an older
  snapshot with no manifest takes `--no-release-check`. Any rebuild means `release --force`,
  then reload and restage.
- Silver goes public only after DHK's row-count check. Hugging Face (gold only, repo
  `davehk/fcc-wireless-towers-and-links`, CC BY 4.0) only after the rebuild checks pass and DHK says go:
  `uv run fccasr --data "$D" hf-stage --out <empty folder> --repo davehk/fcc-wireless-towers-and-links
  --manifest "$D/release/<date>/release-manifest.json"` stages the files, card and manifest and
  uploads nothing. Tables with no rows are left out. Upload and visibility are DHK's, except the weekly
  release below.
- Weekly dataset release: after the site, `scripts/weekly-release.sh` runs `scripts/dataset-release.sh`, which
  puts `ce-publish` on the commit that built the newest week (`release-checkout.sh`) and runs, from it:
  `release`, a check that every table the loads touch exists (exit 3 if not: a first load is DHK's),
  `ddl --apply`, `bq-load` (bronze, silver, gold), `describe`, `publish-uls.sh --include-public`,
  `release-mark`, `parity --expect-public --execute --no-hf`, `hf-stage`, `release-stage`, `hf upload`,
  a new Hugging Face tag `snapshot-<date>` and `parity --no-bigquery` on that tag, all with `--execute`,
  then writes `$D/release/<date>/published.json`. It runs without asking: DHK's standing yes, given by merging
  it. It never creates datasets, changes who can read anything (bq-public, IAM, Hugging Face visibility),
  edits suppressions, or drops or retypes a column. Hugging Face auth on lobster: `hf auth login` or `HF_TOKEN`.
  Log: `$D/logs/dataset-release.log`. A load or upload by hand still needs DHK's yes.
- Release prose lives in `bigquery/dataset.yml` and column text in `bigquery/columns.yml` and
  `bigquery/uls_columns.yml`. Both the BigQuery descriptions and the Hugging Face card are
  generated from them; never hand-edit either output. After editing, run `fccasr ddl` and
  `fccasr uls-ddl`.
- `hf-stage` also writes the agent layer: `llms.txt`, `agents/CONTEXT.md` and
  `agents/semantics.json` (`src/fccasr/agent_docs.py`). Its rules, per-table `notes` and worked
  `questions` live in `dataset.yml` too; table notes also reach the card and BigQuery. Every worked
  question runs on the staged files, and a failing one, or one that returns a name or contact
  column, stops the stage. Design: `docs/design/001-agent-context.md`.
- Vendor extensions live in `vendors/<name>/` (guide: `vendors/README.md`). `fccasr vendor-run`
  reads gold, and public silver if the vendor asks, in a locked DuckDB connection, and writes
  only to `--out`. It is heavy on real data. Publishing a vendor view anywhere needs DHK's yes.

## Weekly Cloud Run job (draft, docs/design/001-cloud-run-pipeline.md)

- `cloud/run-weekly.sh` runs the whole weekly release in the Cloud Run job `fcc-weekly`; state
  lives in `gs://ce-fcc-data-backup/001/data/`. `cloud/setup.sh <step>` prints each GCP step and runs
  it only with `--execute`, which is DHK's call every time.
- One writer: lobster until go-live, the job after. After go-live, copy the bucket down before any
  manual work on lobster. The map stays a manual `fccasr publish` on lobster.

## Rules for this data

- Owner names are blanked wherever `dim_owner.entity_type` is Individual or NULL
  (DHK's decision, PR 44). Don't undo it or expose those names anywhere public;
  `asr_record_url` and `uls_record_url` link to the FCC record instead.
- Contact details live only in bronze.
- `data/suppressions.csv` removes identifiers from every layer. Changing it needs
  DHK's yes, then `rebuild` and a reload of every snapshot.
- `density` writes `results/<snapshot>/` into the repo (committed) and grid cells to
  `$D/density/<snapshot>/`.

## The site (site/, fcc-wireless.dhk.io in the drugs.dhk.io shape; live since 2026-12-27)

- Served from the Namecheap host (A record 66.29.141.227, Let's Encrypt certificate renewed by acme.sh on
  the host). Rollback of the move: restore the CNAME `fcc-wireless` -> `dhk.github.io`. DNS changes are DHK's.
- `fccasr site-export --out <abs folder> [--snapshot-date D] [--uls-snapshot-date D] [--gate linked|current]`
  reads gold and writes the JSON the Astro site in `site/` builds from. Light: it only reads gold.
- `fccasr render --out <folder> --canonical https://fcc-wireless.dhk.io/ --site-links` writes the map, the
  site's home page. Licences default to the latest ULS week on or before the ASR week, so a site for an older
  week never mixes in later licences; `--uls-snapshot-date` pins it.
- Weekly release: `scripts/weekly-release.sh` (cron, after the download) builds the newest downloaded week
  with `build-snapshot.sh` in `ce-build` if it isn't built, then `scripts/site-release.sh` in `ce-fcc-site-release`
  exports, renders, builds and checks every page, packs and deploys it. The deploy runs by itself, without
  asking: DHK's choice on 2026-12-27. Then it releases the datasets (see "Weekly dataset release" above).
  It never touches DNS. Deploy settings: `~/.config/fcc-wireless/deploy.env` on
  lobster (`FCC_SITE_USER`, `FCC_SITE_HOST`, `FCC_SITE_KEY`), never in the repo. Logs:
  `$D/logs/weekly-release.log` and the `ce-run` log. Cron and set-up: `docs/weekly-snapshots.md`.
- Alerts: cron jobs run through `../../scripts/ce-alert`, which adds a Todoist task when one fails;
  `scripts/cert-check.sh` raises a certificate that renewal missed. Set-up: `docs/weekly-snapshots.md`.
- A deploy by hand (`site/scripts/deploy-renderer.sh --execute`, or `site-release.sh` for a week other than
  the newest) still needs DHK's yes.
- The export never carries street addresses, contact details or licensee names, and keeps withheld owner
  names withheld. Don't add them.
