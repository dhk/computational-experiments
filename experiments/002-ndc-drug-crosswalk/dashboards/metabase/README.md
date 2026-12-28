# Metabase test bench for the six dashboard cases

The Evidence dashboards in `../evidence` are the public demos. This folder is the second half of
the test: whether a mainstream point-and-click BI tool gets the same six cases right when it reads
the public BigQuery tables directly. It is run privately; nothing here is published.

## Run it

Metabase's open-source edition (AGPL) in Docker, reading BigQuery:

```bash
docker run -d --name ndc-metabase -p 3000:3000 \
  -v ndc-metabase-data:/metabase-data -e MB_DB_FILE=/metabase-data/metabase.db \
  metabase/metabase:latest
```

Then open http://localhost:3000, add a BigQuery database for project `computational-experiments`,
datasets `ndc` and `ndc_silver`, with a service account that has BigQuery Job User on the project
and Data Viewer on those datasets. Making that service account and its key is DHK's step (an IAM
change). Queries are billed to the project, so give the service account a custom query quota
(bytes per day) in Google Cloud before connecting.

Pin the image to the tag you ran once it works, so a later run tests the same version.

## The six cases: how to try each, and what to watch for

Build each with Metabase's query builder first, not SQL, because that is what most people will use.
Compare the result with the reference SQL: `sql/` for cases 3, 5 and 6, and the DuckDB queries in
`src/ndcx/dashboards.py` for the rest. Record in the findings table below what
Metabase got right and where it misled.

| # | Case | Try in the query builder | The trap |
|---|---|---|---|
| 1 | Drill-down from a package | Question on `ndc_wide` filtered by `ndc11`, then click through to `bridge_product_substance`, `bridge_product_pharm_class`, `bridge_ndc_rxcui`, `bridge_ndc_hcpcs` | Typing a 10-digit NDC without hyphens: it is ambiguous, and padding it silently finds the wrong package. Public links turn off drill-through. |
| 2 | Price over time by class | `fact_nadac_price` joined to `bridge_product_pharm_class_current` on the product (first 9 digits of `ndc11`), weekly median by `classification_for_rate_setting` | NADAC rows are change points, so a weekly median of raw rows only counts packages whose price changed that week. Needs an as-of (carry-forward) join. |
| 3 | Part B versus pharmacy price | `fact_asp_payment_limit` against `fact_nadac_price` through `bridge_ndc_hcpcs` | Dividing payment limit by NADAC per unit compares a HCPCS unit (say 10 mg) with an NDC unit (each, mL, g). `sql/03-part-b-vs-nadac.sql` converts both to per package. |
| 4 | Market churn | `fact_package_change` counted by `change_date` and `change_type`, joined to `dim_labeler` | Grouping by labeler name splits a labeler in two across a rename; join on `labeler_code` and the current name. |
| 5 | Medicaid map | `fact_medicaid_utilisation` summed by `state` for one quarter, on a region map | Suppressed rows have null counts. A sum shows a fully suppressed state as 0 or blank; neither says "suppressed". Leave out state `XX` (national total). |
| 6 | Data quality | `ndc_silver.rejects` by `reason` and `snapshot_date`; NDCs in `fact_nadac_price` not in `dim_package` | Whether a rejects table can be its own page, and whether an anti-join is possible without SQL. `cpt_withheld` counts are only in BigQuery, not on Hugging Face. |

## Findings

| # | Built without SQL? | Correct? | Where it misled | Notes |
|---|---|---|---|---|
| 1 | | | | |
| 2 | | | | |
| 3 | | | | |
| 4 | | | | |
| 5 | | | | |
| 6 | | | | |
