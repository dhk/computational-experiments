# Start here: the NDC–CMS drug crosswalk

U.S. drugs keyed on the National Drug Code (NDC), joined from FDA, NLM and CMS public files: products, packages, ingredients, classes, RxNorm concepts, pharmacy acquisition prices (NADAC), Medicare Part B payment limits (ASP) and Medicaid utilisation. It is public in BigQuery.

## Where it is

| Dataset | What's in it |
|---|---|
| `computational-experiments.ndc` | gold: a star schema, the flat table `ndc_wide` and the `*_current` views. Start here |
| `computational-experiments.ndc_silver` | typed tables per source, `rejects` and the full histories |

Anyone with a Google account can query it. Queries are billed to your own Google Cloud project. Every table and column has a description in BigQuery.

What changed in each weekly snapshot, and anything that could break a query, is in [`CHANGELOG.md`](../CHANGELOG.md).

## Which table

| You want | Use |
|---|---|
| One current row per package, already joined | `ndc_wide` |
| Current packages, products, labelers and their links | `dim_*_current`, `bridge_*_current` |
| How something has changed | `dim_*` and `bridge_*` (with `valid_from`, `valid_to`, `is_current`), `fact_package_change` |
| Packages as of each snapshot | `fact_package_snapshot` (latest only: `fact_package_snapshot_current`) |
| Prices and use | `fact_nadac_price`, `fact_asp_payment_limit`, `fact_medicaid_utilisation` |

## Sample queries

All of these ran against snapshot 2026-12-08.

### Find the packages of a drug

```sql
SELECT ndc11_hyphenated, proprietary_name, labeler_name, package_description,
       nadac_per_unit, nadac_pricing_unit
FROM `computational-experiments.ndc.ndc_wide`
WHERE LOWER(nonproprietary_name) = 'atorvastatin calcium'
  AND directory_status = 'listed'
ORDER BY nadac_per_unit DESC
LIMIT 20;
```

### Price history of one package

```sql
SELECT effective_date, nadac_per_unit, pricing_unit
FROM `computational-experiments.ndc.fact_nadac_price`
WHERE ndc11 = '00093505698'
ORDER BY effective_date;
```

### What changed in the latest snapshot

```sql
SELECT change_type, COUNT(*) AS changes
FROM `computational-experiments.ndc.fact_package_change`
WHERE change_date = (SELECT MAX(snapshot_date)
                     FROM `computational-experiments.ndc.fact_package_snapshot`)
GROUP BY change_type
ORDER BY changes DESC;
```

### Medicaid spend by drug, latest quarter

```sql
WITH latest AS (
  SELECT MAX(quarter_start_date) AS q
  FROM `computational-experiments.ndc.fact_medicaid_utilisation`
)
SELECT LOWER(w.nonproprietary_name) AS drug,
       ROUND(SUM(m.total_amount_reimbursed)) AS total_reimbursed
FROM `computational-experiments.ndc.fact_medicaid_utilisation` AS m
LEFT JOIN `computational-experiments.ndc.ndc_wide` AS w USING (ndc11)
WHERE m.is_national_total
  AND m.quarter_start_date = (SELECT q FROM latest)
GROUP BY drug
ORDER BY total_reimbursed DESC
LIMIT 10;
```

A null `drug` collects NDCs that have no name in `ndc_wide`.

### Part B payment limit for the packages behind a HCPCS code

```sql
SELECT h.hcpcs_code, a.payment_limit, a.hcpcs_code_dosage,
       w.ndc11_hyphenated, w.proprietary_name, h.bill_units_per_pkg
FROM `computational-experiments.ndc.bridge_ndc_hcpcs_current` AS h
JOIN `computational-experiments.ndc.fact_asp_payment_limit` AS a USING (hcpcs_code, effective_quarter)
LEFT JOIN `computational-experiments.ndc.ndc_wide` AS w USING (ndc11)
WHERE h.hcpcs_code = 'J1650'
ORDER BY w.ndc11_hyphenated;
```

### Labelers that have been renamed

```sql
SELECT labeler_code, labeler_name, valid_from, valid_to
FROM `computational-experiments.ndc.dim_labeler`
WHERE labeler_code IN (SELECT labeler_code
                       FROM `computational-experiments.ndc.dim_labeler`
                       GROUP BY labeler_code HAVING COUNT(*) > 1)
ORDER BY labeler_code, valid_from;
```

## Before you trust a number

- **Joins can multiply rows.** A package can have several RxNorm concepts or HCPCS codes, and a product several substances and classes.
- **Prices are in different units.** NADAC is per NDC unit and the ASP limit is per HCPCS billing unit. Convert before comparing them.
- **Suppressed is not zero.** CMS suppresses Medicaid cells under 11; they are null here, so sums are lower bounds.
- **National totals are rows too.** In Medicaid utilisation, use `is_national_total` or exclude it; don't add both.
- **Version history is short.** It begins with the first snapshot, 2026-12-05. NADAC prices go back to January 2025.
- **CPT codes are not included**, because of the AMA's licence.
- An NDC listing does not mean FDA approval or Medicare or Medicaid coverage.

## Licence and credit

[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Credit: Dave Holmes-Kinsella (github.com/dhk/computational-experiments), from U.S. Food and Drug Administration, National Library of Medicine and Centers for Medicare & Medicaid Services public data. This product uses publicly available data courtesy of the U.S. National Library of Medicine (NLM), National Institutes of Health, Department of Health and Human Services; NLM is not responsible for the product and does not endorse or recommend this or any other product. Not endorsed by FDA or CMS.

## More documentation and discussion

| What | Where |
|---|---|
| Research question and acceptance criteria | [Open Research Ledger #4](https://github.com/dhk/open-research-ledger/issues/4) |
| Plan and what's left (Hugging Face, BI corpus, page, release command) | [Issue #96](https://github.com/dhk/computational-experiments/issues/96) |
| Sources, licences and schema | [`design/001-ndc-public-dataset.md`](design/001-ndc-public-dataset.md) |
| Release decisions: names, withholding, retention, snapshots | [`design/002-release-decisions.md`](design/002-release-decisions.md) |
| Loading, checks and access | [`../bigquery/README.md`](../bigquery/README.md) |
| Releasing a snapshot | [`runbook.md`](runbook.md) |
