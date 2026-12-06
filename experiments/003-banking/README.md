# Experiment 003: U.S. bank entities and ownership with history

A public view of U.S. banks, holding companies and branches, and who has controlled whom over time, built from the Federal Reserve's National Information Center (NIC) structure files. It is meant as a public dataset in BigQuery, the first of three banking phases (entities and ownership, then Call Reports, then HMDA), and as a testbed for dashboard tools.

## Status

Phase 1 pipeline built, tested on synthetic data and run locally on the real NIC files of 2026-12-04. No Google Cloud resource exists yet, and nothing is public. The BigQuery steps are in [`bigquery/README.md`](bigquery/README.md).

- [x] Source, licence and schema proposal: [`docs/design/001-banking-public-dataset.md`](docs/design/001-banking-public-dataset.md)
- [x] Phase 1 pipeline (register, bronze, silver, gold) on synthetic data, with tests
- [x] Owner's decisions on licence, scope, project and dataset names, and when silver and gold go public (2026-12-04)
- [x] First real local load: NIC files dated 2026-12-04, 0 rejected rows (see the design note's "First real load")
- [ ] Top-holder comparison with FDIC (phase 1b)
- [ ] Phase 1b: FDIC institutions and history
- [ ] Dashboard demos

## Try it on the sample

```sh
uv sync --extra dev
uv run pytest -q
uv run bankdata sample      # two made-up snapshots into data/raw/
uv run bankdata rebuild     # bronze, silver, gold under data/
uv run bankdata bq-load 2026-08-12   # prints bq load commands; runs nothing without --execute
```

## Real data

FFIEC does not offer stable per-file links and is reported to block automated downloads, so the pipeline does not download. Save the five CSV zips from the [NIC download page](https://www.ffiec.gov/npw/FinancialReport/DataDownload) into `data/raw/<date>/`, using the date the page shows for the files, then:

```sh
uv run bankdata register 2026-08-12
uv run bankdata build 2026-08-12
```

The column names and codes in `src/bankdata/schema.py` were checked against the FFIEC data dictionary and the 2026-12-04 files. `reports/<date>.json` lists any expected column that was missing and any source column that was not mapped.

## Approach

The same conventions as [Experiment 001](../001-spatial-density/): medallion layers built locally in DuckDB, Parquet files loaded into BigQuery, a star schema in gold, SCD Type 2 entity history, a private bronze layer, and silver and gold layers intended to be public and credited to the Federal Reserve.

## Licence

Code: [MIT](LICENSE). Data: [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) on the derived tables, crediting the Federal Reserve/FFIEC and FDIC.
