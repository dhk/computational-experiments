# CLAUDE.md: Experiment 002 (NDC drug crosswalk)

Read the root `CLAUDE.md` first. This file adds what is specific to `ndcx`.

## What it builds

An NDC-keyed drug dataset from FDA (NDC Directory, NSDE), NLM (RxNorm prescribable),
and CMS (NADAC, ASP, Medicaid rebate list, State Drug Utilization Data). BigQuery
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

## BigQuery

- After a change to tables: `bq-sync` (dry run), then `bq-sync --execute`.
- Load: `bq-load <date>`, then `--execute`; it re-runs `bq-sync` afterwards to restore
  descriptions. Per-snapshot partitions load with `--replace`, so reloading is safe.
- Public read: `bq-public` prints the grants for `ndc_silver` and `ndc`; `--execute`
  needs DHK's yes in this session. `ndc_bronze` is never public.

## Rules for this data

- CPT codes (AMA licensed) must never reach silver or gold; they stay in bronze.
  Before any public step, confirm 0 CPT codes and check `ndc_silver.rejects`.
- RxNorm comes from NLM's Current Prescribable Content only. ATC and USP are excluded.
