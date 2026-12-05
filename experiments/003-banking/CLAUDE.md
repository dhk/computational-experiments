# CLAUDE.md: Experiment 003 (banking)

Read the root `CLAUDE.md` first. This file adds what is specific to `bankdata`.
Until PR 13 merges, the code lives on branch `feat/003-banking-phase1`.

## What it builds

Phase 1: the FFIEC NIC bank structure (entities, relationships, transformations) as
SCD Type 2 entity history, top-tier holders and structure events. FDIC is phase 1b;
Call Reports and HMDA come later. BigQuery datasets `banking_bronze` (private),
`banking_silver` and `banking` (gold).

## Where to run

- Worktree: `/home/dhk/src/ce-banking`.
- Data: `--data /home/dhk/data/banking` (outside the repo).
- Set up: `uv sync --extra dev`. Tests: `uv run pytest -q`.

## Pipeline

- FFIEC blocks automated download. DHK saves the five NIC files by hand
  (CSV_ATTRIBUTES_ACTIVE, CSV_ATTRIBUTES_CLOSED, CSV_ATTRIBUTES_BRANCHES,
  CSV_RELATIONSHIPS, CSV_TRANSFORMATIONS) into `raw/<date>/`, then `register <date>`.
  Never try to script the download.
- Heavy (use `../../scripts/ce-run --heavy`): `build`, `rebuild`.
- BigQuery: `datasets`, `bq-sync`, `bq-load <date>` each print first. Creating the
  datasets and the first load need DHK's yes; public read (`bq-public --execute`)
  needs a separate yes after he has checked the first real load.

## Rules for this data

- Licence CC BY 4.0. Publish street addresses only for banks and branches (DHK's decision, recorded in PR 13).
