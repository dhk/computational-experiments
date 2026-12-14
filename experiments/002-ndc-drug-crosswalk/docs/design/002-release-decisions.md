# Release decisions for Experiment 002

The decision sheet from the release playbook in issue #96: everything that, if decided after the data is built, forces a rebuild, reload or restage. Owner sign-off on 2026-12-07 (issue #96, decisions 1 to 7). Order agreed: BigQuery first, Hugging Face after.

Changing a line here is allowed, but it is a scheduled change with a rebuild, not a surprise.

## Names

| What | Value | Status |
|---|---|---|
| BigQuery datasets | `computational-experiments.ndc` (gold), `ndc_silver`, `ndc_bronze` | Final: already loaded, not to be renamed |
| Hugging Face repo | `davehk/ndc-drug-crosswalk` (dataset, staged by `ndcx hf-stage`) | Picked by the owner on 2026-12-13; not created yet |
| Web page address | to be picked | Open: decided with Hugging Face |
| Public title | proposed: "NDC drug crosswalk: FDA, RxNorm and CMS drug data by NDC" (`ndcx/release_text.py`) | Open: owner to confirm before the first upload |

## Where each layer goes

| Layer | BigQuery | Hugging Face | Page |
|---|---|---|---|
| Bronze | private (`ndc_bronze`) | never | never |
| Silver | public (`ndc_silver`) | no | no |
| Gold | public (`ndc`) | yes | reads gold |

Public read in BigQuery is `roles/bigquery.dataViewer` for `specialGroup:allAuthenticatedUsers` and for `allUsers` (anyone), matching the live Experiment 001 datasets. The owner chose anyone on 2026-12-08. `ndcx bq-public` grants the signed-in entry; `allUsers` is added by hand, as it was for Experiment 001. Readers' queries bill their own project.

## What is withheld

| What | Rule | Enforced by |
|---|---|---|
| CPT codes (AMA licence) | Never in silver or gold. CPT-coded ASP rows stay in bronze; rejects count them with no value. | `silver.py` (`CPT_SHAPED`), `ndcx bq-check` |
| Medicaid small cells | Kept null as CMS suppresses them (under 11). Never filled. | as delivered by CMS |
| Labeler names | Published, including labelers named after a person. | none |
| RxNorm | Current Prescribable Content only, SAB `RXNORM`. | `register`, `build`, silver |

Labeler names were checked on 2026-12-07: of 2,349 names with no company word, at least 50 look like people (personal names, MD-style credentials, practices named after a person). The owner decided on 2026-12-07 to publish them all, so no withholding rule applies to labeler names.

## Licence and credit

CC BY 4.0 on silver and gold, crediting FDA, NLM and CMS, with NLM's statement and the FDA and CMS caveats in each dataset description (`bigquery.py`). Code is MIT.

## Retention

Nothing expires: no table, partition or dataset default expiration. `ndcx retention --check` fails if any is set; `bq-load --execute` runs it after every load, and `bq-check` counts it as a problem. Experiment 001 lost this when a rename copied a 60-day sandbox expiry (issue #60).

## Snapshots

The first release is the 2026-12-05 snapshot, already loaded privately. Cadence after that is weekly.

## Gates before anything is public

`ndcx bq-public --execute --snapshot <date>` runs `ndcx bq-check <date>` first and refuses if any of these fail:

- every table's row count in BigQuery matches the local build for that snapshot;
- no CPT-shaped code in any silver or gold code column, and no CPT reject shows its value;
- `ndc_bronze` has no public access entry;
- nothing expires;
- every table matches the repo's definition, with descriptions (`bq-sync` has nothing to do).

Hugging Face and page parity join these when the shared release command lands.

## Out of scope for v1

NSDE and MDRP history backfill, UNII codes, RxNorm's ingredient hierarchy in gold, Part D formulary, MED-RT and SPL (design note, "As built"). The BI document corpus and the page follow BigQuery and Hugging Face (issue #96, phases 3 and 4).
