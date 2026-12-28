# Experiment 002: NDC–CMS drug crosswalk

An integrated, public view of U.S. drugs keyed on the National Drug Code (NDC): products, packages, ingredients, therapeutic classes, RxNorm concepts and the CMS files that price and pay for them. It is meant as a public dataset in BigQuery and as a testbed for dashboard tools.

**To use the data, [start here](docs/start-here.md).**

**What changed in each snapshot: [`CHANGELOG.md`](CHANGELOG.md).**

## Status

Silver and gold are public in BigQuery (`computational-experiments.ndc` and `ndc_silver`), first released 2026-12-08. Release decisions are in [`docs/design/002-release-decisions.md`](docs/design/002-release-decisions.md); the plan is issue #96.

- [x] Source, licence and schema proposal: [`docs/design/001-ndc-public-dataset.md`](docs/design/001-ndc-public-dataset.md)
- [x] Owner's decisions on exclusions, licence, project and scope (approved 2026-12-05)
- [x] Pipeline (acquire, bronze, silver, gold) with Medicaid State Drug Utilization Data
- [x] BigQuery table definitions, column descriptions and delta sync: [`bigquery/README.md`](bigquery/README.md)
- [x] First real build and private BigQuery load (snapshot 2026-12-05)
- [x] Release decisions signed off (2026-12-07)
- [x] `ndcx bq-check` passes, and silver and gold are public (snapshot 2026-12-08)
- [ ] Hugging Face dataset (gold)
- [ ] BI document corpus
- [ ] Visualization page: the export step is `ndcx site-export` (below); the site itself is built in a separate repository from brief 003 (`docs/design/003-public-site.md`, in [PR #105](https://github.com/dhk/computational-experiments/pull/105))

## Approach

The same conventions as [Experiment 001](../001-spatial-density/): medallion layers built locally in DuckDB, a star schema in gold, SCD Type 2 histories, weekly snapshots, a private bronze layer, and public silver and gold layers credited to FDA, NLM and CMS.

## Running it

```
uv sync --extra dev
uv run pytest -q
uv run ndcx sample && uv run ndcx rebuild   # builds every layer from the made-up snapshots
uv run ndcx site-export                     # static JSON for the public drug site, from gold only
```

`site-export` writes `data/site/<snapshot>/`: `meta.json`, `schema.json` (gold tables, columns and views from the checked-in BigQuery definitions), one `products/<product NDC>.json` per product with a NADAC price or Medicaid use, and sharded search files under `search/` covering every package. Medicaid cells carry a status (`reported`, `partial` as a lower bound, `hidden`, `no_row`), and a change from the quarter before is computed only when both quarters are complete. The Part B comparison is left out until its unit conversion is checked on real rows.

## Licence

Code: [MIT](LICENSE). Silver and gold data: [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), crediting FDA, NLM and CMS; see [`bigquery/README.md`](bigquery/README.md).
