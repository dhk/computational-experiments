# Experiment 002: NDC–CMS drug crosswalk

An integrated, public view of U.S. drugs keyed on the National Drug Code (NDC): products, packages, ingredients, therapeutic classes, RxNorm concepts and the CMS files that price and pay for them. It is meant as a public dataset in BigQuery and as a testbed for dashboard tools.

## Status

Proposal only. Nothing is built, no Google Cloud resource exists, and nothing is public.

- [x] Source, licence and schema proposal: [`docs/design/001-ndc-public-dataset.md`](docs/design/001-ndc-public-dataset.md)
- [ ] Owner's decisions on exclusions, licence, project and scope
- [ ] Pipeline (acquire, bronze, silver, gold) on synthetic data
- [ ] First real load and checks
- [ ] Dashboard demos

## Approach

The same conventions as [Experiment 001](../001-spatial-density/): medallion layers built locally in DuckDB, a star schema in gold, SCD Type 2 histories, weekly snapshots, a private bronze layer, and public silver and gold layers credited to FDA, NLM and CMS.

## Licence

Code: [MIT](LICENSE). Data licence to be decided; see the design note.
