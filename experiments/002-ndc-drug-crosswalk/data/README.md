# Data

Nothing under this directory is committed except this README and `.gitignore`.

```text
data/
  raw/<snapshot_date>/          source files as downloaded or placed by hand, manifest.json
  bronze/<table>/<date>/        every source file and field, as text, with lineage
  silver/<table>/<date>/        typed tables, split FDA lists, rejects
  silver/*_history.parquet      SCD Type 2 histories (cumulative)
  gold/*.parquet                star schema, rebuilt on every run
  reports/<date>.json           row counts, parse statistics, the source manifest
```

## Getting a snapshot's files

`uv run ndcx acquire` downloads the files that have stable addresses into `raw/<today>/` and records each one's URL, retrieval time, HTTP Last-Modified, size and SHA-256 in `manifest.json`:

| File | Source |
|---|---|
| `ndctext.zip` | FDA NDC Directory, text version |
| `ndc_excluded.zip` | FDA NDC Directory, excluded products |
| `RxNorm_full_prescribe_*.zip` | NLM RxNorm Current Prescribable Content (no UMLS licence needed) |
| `Core_MEDRT_XML.zip` | VA MED-RT Core release, XML, from NCI EVS (public domain) |
| `desc<year>.zip`, `supp<year>.zip` | NLM MeSH descriptor and supplementary concept records, XML, for the newest year that downloads (`sources.MESH_YEAR` for a hand-run `acquire`) ([NLM terms](https://www.nlm.nih.gov/databases/download/terms_and_conditions_mesh.html): free, credit NLM, name the MeSH year) |
| `doid.obo` | Human Disease Ontology, OBO, from its OBO PURL (CC0) |
| `mondo.obo` | Mondo Disease Ontology, OBO, from its OBO PURL (CC BY 4.0, credit the Monarch Initiative) |

Only the licence-free part of RxNorm is used. `register` and `build` refuse any other RxNorm or UMLS file (the full RxNorm release, or a zip holding UMLS `MR*.RRF` files), and silver and gold keep only RxNorm's own rows (`SAB = 'RXNORM'`), not names or NDCs that other sources assert.

`uv run ndcx acquire --medicaid` also finds NADAC, State Drug Utilization Data and the Medicaid Drug Rebate Program product file in data.medicaid.gov's catalogue and downloads them as `nadac_<year>.csv`, `sdud_<year>.csv` and `mdrp_product.csv`. It takes the latest year of NADAC and SDUD unless you pass `--nadac-year` or `--sdud-year`; add `--list` to see the URLs without downloading. The catalogue address and dataset titles it matches are unverified, because this environment can't reach data.medicaid.gov; if it finds nothing, side-load the files as below.

The weekly refresh (`docs/weekly-refresh.md`) also downloads NSDE from FDA's fixed zip address. The ASP files have no stable download address, and `acquire` doesn't fetch NSDE, so for a hand-made snapshot download them by hand into the same folder, give them a name that starts as below, then run `uv run ndcx register <date>` to add them to the manifest. The build refuses any file that isn't in the manifest.

| Name starts with | Source | Notes |
|---|---|---|
| `nsde` | FDA Comprehensive NDC SPL Data Elements file | CSV |
| `nadac` | CMS NADAC | CSV; several files (one per year) are allowed |
| `asp_payment_limit` | CMS ASP payment limit file | Save the Excel file as CSV. Put the quarter in the name, as in `asp_payment_limit_2026q4.csv`, or the snapshot's quarter is used |
| `asp_ndc_hcpcs` | CMS ASP NDC–HCPCS crosswalk | As above |
| `mdrp_product` | CMS Medicaid Drug Rebate Program product file | CSV |
| `sdud` | CMS Medicaid State Drug Utilization Data | CSV; several files (one per year) are allowed |
| `icd10cm*descriptions*.zip` (any case) | CDC NCHS ICD-10-CM code descriptions zip, as downloaded (for example `icd10cm-CodesDescriptions-2027.zip`) | Read: the `icd10cm-order-<year>.txt` member. The fiscal year comes from the member's name. Public domain; credit NCHS |
| `icd10cm*table*index*.zip` (any case) | CDC NCHS ICD-10-CM table and index zip, as downloaded | Read: the `icd10cm-tabular-<year>.xml` member (CDC's 2027 zip names it `icd10cm-tabular_-2027.xml`), for chapters and blocks. Optional: without it codes have no block |

The ICD-10-CM files come from CDC's NCHS ICD-10-CM page, one release per fiscal year (from 1 October), so they change once a year; place both zips in the first snapshot after a release.

Every file is optional. A layer is rebuilt only from the sources present in that snapshot, and a missing source never closes a history.

## Building

```text
uv run ndcx build 2026-12-06       # bronze, silver (SCD2 merge), gold
uv run ndcx rebuild                # every snapshot in raw/, oldest first
uv run ndcx sample                 # writes two made-up snapshots to try the pipeline
```

`build` logs each step to stderr as it goes (`-q` silences it) and prints a short
summary: rows per source, missing and unexpected columns, rejects by reason and
rows per table. The full report is always written to `reports/<date>.json`
(`--full-report` prints it). Bronze parses several sources at once, one per CPU;
`--workers 1` runs them one at a time if memory is tight.


Check `reports/<date>.json` after the first real build. The column lists in `src/ndcx/sources.py` come from each source's published field definitions and have not been checked against real files: any `unexpected_columns` or `missing_columns` it reports means a list needs updating.

## Licensed codes

Bronze keeps the CMS files as delivered, so it holds CPT codes, which the AMA's licence forbids republishing. Silver and gold keep HCPCS Level II codes only and record withheld CPT rows in `rejects` without the code. That is why bronze stays private.
