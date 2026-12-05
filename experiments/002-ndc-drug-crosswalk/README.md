# Experiment 002: NDC–CMS drug crosswalk

An integrated, public view of U.S. drugs keyed on the National Drug Code (NDC): products, packages, ingredients, therapeutic classes, RxNorm concepts and the CMS files that price and pay for them. It is meant as a public dataset in BigQuery and as a testbed for dashboard tools.

## Status

Pipeline built and tested on made-up files. No Google Cloud resource exists yet, and nothing is public.

- [x] Source, licence and schema proposal: [`docs/design/001-ndc-public-dataset.md`](docs/design/001-ndc-public-dataset.md)
- [x] Owner's decisions on exclusions, licence, project and scope (approved 2026-12-05)
- [x] Pipeline (acquire, bronze, silver, gold) on synthetic data, Medicaid State Drug Utilization Data included
- [x] BigQuery table definitions and dry-run commands: [`bigquery/README.md`](bigquery/README.md)
- [ ] Download real files ([`data/README.md`](data/README.md)) and check the build report
- [ ] First real load and checks
- [ ] Dashboard demos

## Approach

The same conventions as [Experiment 001](../001-spatial-density/): medallion layers built locally in DuckDB, a star schema in gold, SCD Type 2 histories, weekly snapshots, a private bronze layer, and public silver and gold layers credited to FDA, NLM and CMS.

## Running it

```
uv sync --extra dev
uv run pytest -q
uv run ndcx sample && uv run ndcx rebuild   # builds every layer from the made-up snapshots
```

## Licence

Code: [MIT](LICENSE). Silver and gold data: [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), crediting FDA, NLM and CMS; see [`bigquery/README.md`](bigquery/README.md).
