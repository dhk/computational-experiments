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
- Data: `--data /home/dhk/src/ce-ndc/experiments/002-ndc-drug-crosswalk/data`.
- Set up: `uv sync --extra dev`. Tests: `uv run pytest -q`.

## Pipeline

- `acquire --medicaid` downloads FDA, NLM, NADAC, SDUD and the rebate file. ASP and
  NSDE are placed by hand (`data/README.md`), then `register <date>`.
- `build <date>` builds one snapshot. A second build of a date already in history
  skips the history merge, so after a code fix use `rebuild` (no date), which starts
  again from `raw/`.
- Heavy (use `../../scripts/ce-run --heavy`): `build`, `rebuild`. `build --workers 1`
  parses one source at a time when memory is tight.
- SDUD is the large source. Load one recent year and check its size before history.
- Weekly: `scripts/weekly-refresh.sh` (cron, from `/home/dhk/src/ce-ndc-cron`) downloads only the
  sources that changed, builds and checks the snapshot, and stops before BigQuery unless
  `--publish`. NSDE now downloads from FDA's fixed zip; ASP stays by hand. See
  `docs/weekly-refresh.md`.

## BigQuery

- After a change to tables: `bq-sync` (dry run), then `bq-sync --execute`.
- Load: `bq-load <date>`, then `--execute`; it re-runs `bq-sync` afterwards to restore
  descriptions. Per-snapshot partitions load with `--replace`, so reloading is safe.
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
  XML, which outside data keys on (docs/design/004-mesh-descriptors.md). `MESH_YEAR` in
  `sources.py` names the production year acquire fetches (2026); bump it once NLM's next-year
  files download as real zips, usually in January.
