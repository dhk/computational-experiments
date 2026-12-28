# CLAUDE.md: Experiment 001 (FCC ASR and ULS)

Read the root `CLAUDE.md` first. This file adds what is specific to `fccasr`.

## What it builds

FCC Antenna Structure Registration (towers) and ULS licences (antennas, beams,
microwave paths), bronze/silver/gold in DuckDB, loaded to BigQuery datasets
`fcc_wireless_bronze` (private), `fcc_wireless_silver` and `fcc_wireless` (gold), plus the
public tower map at fcc-wireless.dhk.io (the `gh-pages` branch). ULS tables carry a `uls_`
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
- `fccasr publish --execute` replaces the public map on `gh-pages`. Ask DHK first.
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
  uploads nothing. Tables with no rows are left out. Upload and visibility are DHK's.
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

## Rules for this data

- Owner names are blanked wherever `dim_owner.entity_type` is Individual or NULL
  (DHK's decision, PR 44). Don't undo it or expose those names anywhere public;
  `asr_record_url` and `uls_record_url` link to the FCC record instead.
- Contact details live only in bronze.
- `data/suppressions.csv` removes identifiers from every layer. Changing it needs
  DHK's yes, then `rebuild` and a reload of every snapshot.
- `density` writes `results/<snapshot>/` into the repo (committed) and grid cells to
  `$D/density/<snapshot>/`.

## The site (site/, fcc-wireless.dhk.io in the drugs.dhk.io shape; not deployed yet)

- `fccasr site-export --out <abs folder> [--gate linked|current]` reads gold (ASR, and ULS when built) and
  writes the JSON the Astro site in `site/` builds from. Light: it only reads gold.
- `fccasr render --out <folder> --canonical https://fcc-wireless.dhk.io/map/` writes the map for the site's `/map/`.
- Build, pack and trial commands are in `site/README.md`. `site/scripts/deploy-renderer.sh --execute`
  publishes: ask DHK first. So does any DNS change for fcc-wireless.dhk.io, which still points at GitHub
  Pages; `fccasr publish` stays the way the live map is updated until he switches.
- The export never carries street addresses, contact details or licensee names, and keeps withheld owner
  names withheld. Don't add them.
