# A public U.S. banking dataset in BigQuery: who owns which bank, and when

- **Experiment:** 003, public banking dataset. No Research Ledger entry yet (see *Decisions*).
- **Request UUID:** `e4beb777-e698-4e3d-9741-4403647e72e4`
- **Date:** 2026-12-05
- **Status:** decisions taken (see the end of this note); phase 1 pipeline runs on synthetic data. No Google Cloud resource has been created, nothing has been loaded, and nothing is public.

## Question

The owner wants a public banking dataset in BigQuery, built the same way as Experiment 001 ([design](../../../001-spatial-density/docs/design/001-bigquery-public-dataset.md)) and Experiment 002's proposal: medallion layers, a star schema in gold, SCD Type 2 for ownership and status, a private bronze layer, public silver and gold under CC BY 4.0 crediting the source agencies, scheduled refreshes, gold tables a dashboard tool can read directly, and visualization demos before any approach to Google's Public Datasets Program.

The priority order comes from the owner's shortlist ("Public datasets to build: telecom, healthcare, banking", 2026-12-05):

1. A table of banks and who owns them, **with history**, from the FFIEC National Information Center (NIC) and FDIC data. Google's public `fdic_banks` dataset shows only the current picture.
2. Call Reports (bank financials).
3. HMDA (mortgage lending).

This note covers the sources and their terms, how the entity and ownership history is built, the proposed tables, the phases, and the decisions that are the owner's.

## Recommendation

1. **Make NIC the spine.** Its `ID_RSSD` is the Federal Reserve's permanent identifier for every bank, holding company, branch and many non-bank subsidiaries, and its relationships and transformations files are themselves dated histories (section 2). FDIC data joins on the FDIC certificate number that NIC carries.
2. **Use the source's own dates for ownership, and our snapshots for everything else.** NIC records each parent–offspring relationship with a start and end date, so ownership history back to whatever NIC holds comes for free. Entity attributes (name, charter, regulator, status) come only as current or last-known values, so their history starts at our first load, with FDIC's structure-change events as a backfill in phase 1b (section 3).
3. **Publish a derived "top holder" table.** For each institution and each date range, the top-tier holding company that controls it, computed by walking direct controlling relationships. This is the table that answers "who owned this bank in 2008", and nothing in Google's catalogue has it.
4. **Phase 1 is NIC only; FDIC is phase 1b.** NIC alone gives entities, ownership, mergers and failures. FDIC adds structure-change events, failure details and branch coordinates, and lets us check the top-holder table against FDIC's own `RSSDHCR` field.
5. **Same architecture as Experiments 001 and 002:** DuckDB builds every layer locally as Parquet; batch loads to BigQuery. Proposed project and datasets: `computational-experiments`, with `banking_bronze` (private), `banking_silver` and `banking` (gold). Call Reports and HMDA later add tables to the same three datasets, so they share one entity dimension.
6. **Licence as Experiment 001:** CC BY 4.0 on the derived tables, crediting the Federal Reserve/FFIEC and FDIC. The sources are federal works (section 1).

## 1. Sources and terms

All three agencies are U.S. federal agencies; works of the U.S. Government are not eligible for copyright ([17 U.S.C. § 105](https://www.law.cornell.edu/uscode/text/17/105)). Where an agency states a licence, it is below. Where it states none, that is said plainly.

| Source | What it holds | Format and cadence | Stated terms | Phase |
|---|---|---|---|---|
| [FFIEC NIC bulk data](https://www.ffiec.gov/npw/FinancialReport/DataDownload) | Institution attributes (active, closed, branches), ownership relationships, transformations (mergers, splits, sales, failures) | Five zipped files, each as CSV or XML ("identical datasets"); the page showed all five dated 8/12/2026 on 2026-12-05. "Only currently published data are available"; no fixed schedule stated | None stated on the download page or the [NIC About page](https://www.ffiec.gov/npw/Home/About) | 1 |
| [FDIC BankFind Suite API](https://api.fdic.gov/banks/docs/) | Institutions, locations, history (structure-change events), failures, Summary of Deposits, financials, demographics | JSON or CSV over HTTP; no API key required ("Users are currently not required to register") | No terms on the API page. Data.gov's records for the API and for FDIC institution data carry the U.S. Public Domain label `https://www.usa.gov/publicdomain/label/1.0/` ([API record](https://catalog.data.gov/dataset/fdic-bankfind-suite-api); [institutions record](https://catalog.data.gov/dataset/fdic-institutions-name-and-location)) | 1b |
| [FFIEC Central Data Repository, Call Reports](https://cdr.ffiec.gov/public/PWS/DownloadBulkData.aspx) | Every filer's Call Report items per quarter | Tab-delimited or XBRL, single period or four periods; Call data last updated 11/14/2026 when checked | None stated on the bulk download page | 2 |
| [HMDA public data](https://catalog.data.gov/dataset/hmda-public-data-starting-in-2017) (FFIEC, published by CFPB) | Loan-level mortgage applications, with lender identifiers | Annual (`R/P1Y` on data.gov) | Data.gov's record states no licence | 3 |

**Attribution.** None of the sources asks for a specific credit line that I found. Proposed, in each public dataset's description: *"Source: Board of Governors of the Federal Reserve System / FFIEC National Information Center, and Federal Deposit Insurance Corporation BankFind Suite, retrieved YYYY-MM-DD. Transformed by Dave Holmes-Kinsella (github.com/dhk/computational-experiments); not endorsed by the Federal Reserve, FFIEC or FDIC."*

**Personal data.** NIC's 44 entity types are all institution types (banks, holding companies, branches, agencies, Edge corporations, broker-dealers and so on); none is a natural person ([third-party code list](https://andenick.github.io/bank-data-dictionary/data/nic_code_lists/), to confirm against the official dictionary). So, unlike the FCC data, there are no individuals' contact details to hold back in principle. Two cautions remain: small holding companies may list a home as their street address, and the full column list is unverified. The pipeline therefore keeps bronze private, drops any phone, fax or email column from silver, and keeps street address lines in silver only for depository institutions and branches (section 4). This is a decision for the owner.

**What Google already hosts.** The shortlist found `fdic_banks` (institutions, locations, code tables) in Google's catalogue, with freshness unverified, and `cfpb_complaints` and `sec_quarterly_financials` as datasets to join to rather than rebuild. I could not query `bigquery-public-data` from here (no Google Cloud credentials). Check before the first load:

```sql
SELECT table_name, TIMESTAMP_MILLIS(last_modified_time) AS last_modified, row_count
FROM `bigquery-public-data.fdic_banks.__TABLES__`;
```

## 2. The NIC files

The download page lists five files in each format but no file names ([FFIEC](https://www.ffiec.gov/npw/FinancialReport/DataDownload)). Two independent repositories that use the files name them `CSV_ATTRIBUTES_ACTIVE`, `CSV_ATTRIBUTES_CLOSED`, `CSV_ATTRIBUTES_BRANCHES`, `CSV_RELATIONSHIPS` and `CSV_TRANSFORMATIONS` ([mplosser/data_nic](https://github.com/mplosser/data_nic); [andenick NIC guide](https://andenick.github.io/bank-data-dictionary/NIC_STRUCTURE_GUIDE/)). The first also says that FFIEC blocks automated downloads, so the files must be saved by hand. The pipeline therefore takes manually downloaded zips and records their checksums (`bankdata register`), as Experiment 001 does for the FCC files.

The official reference is the Federal Reserve's *Bulk Data Download — Data Dictionary and Reference Guide*, linked from the download page. I could not open it from here. The field descriptions below come from the andenick guide, which cites that dictionary (Document Version 2.0, Rev. 4/25), and must be checked against it on the first real download.

| File | Rows (per andenick guide) | Grain | Key fields |
|---|---|---|---|
| Attributes, active | 61,080 | Current instance of each open institution | `ID_RSSD`, `D_DT_START`, `DT_END` (99991231 = current), `NM_LGL`, `ENTITY_TYPE`, `CHTR_TYPE_CD`, `PRIM_FED_REG`, `BHC_IND`, `FHC_IND`, `BROAD_REG_CD`, `EST_TYPE_CD`, `ORG_TYPE_CD`, `ID_FDIC_CERT`, `ID_OCC`, `ID_NCUA`, `ID_LEI` |
| Attributes, closed | 160,494 | Last instance of each closed or failed institution | as above, plus `REASON_TERM_CD`, `DT_EXIST_TERM` |
| Attributes, branches | 172,819 | Last instance of each branch | as above, plus `ID_RSSD_HD_OFF` (head office) |
| Relationships | 284,934 | One row per version of a parent–offspring relationship | `ID_RSSD_PARENT`, `ID_RSSD_OFFSPRING`, `D_DT_START`, `DT_END`, `RELN_LVL`, `CTRL_IND`, `PCT_EQUITY`, `PCT_EQUITY_BRACKET`, `EQUITY_IND`, `REG_IND`, `FC_IND` |
| Transformations | 58,749 | One row per structure event | `ID_RSSD_PREDECESSOR` (the guide warns the Fed's own spelling may differ; the parser accepts `ID_RSSD_PRECESSOR` too), `ID_RSSD_SUCCESSOR`, `DT_TRANS`, `TRNSFM_CD`, `ACCT_METHOD` |

Codes the pipeline decodes (checked on 2026-12-05 against the FFIEC NPW Data Dictionary; the full lists are in `schema.py`): `TRNSFM_CD` 1 merger or purchase and assumption without failure, 5 split, 7 sale of assets, 9 charter retained under a new RSSD, 50 failure with assistance; `RELN_LVL` 1 direct, 2 indirect, 3 2G3 (repealed 1996), 4 debt previously contracted; `CTRL_IND` 1 controlled, 2 non-controlled; `REASON_TERM_CD` 1 voluntary liquidation, 2 closure, 3 inactive, 4 failure with the entity continuing, 5 failure with the entity ceasing. Integer `DT_*` dates are `YYYYMMDD`; `D_DT_*` are timestamps.

**Unverified:** how far back the relationship and transformation histories go, whether the attributes files ever hold more than one instance per `ID_RSSD`, the CSV header spelling, delimiter and encoding, and the full 74-column attribute list. The parser tolerates header variants, non-UTF-8 bytes and unknown columns, keeps every column in bronze, and reports what it found.

## 3. Building history

There are two kinds of time in this data, and the design keeps them apart.

- **Valid time, from the source.** NIC dates each relationship (`D_DT_START` to `DT_END`) and each transformation (`DT_TRANS`). These are the Fed's statement of when something was true. Ownership history uses them directly: one silver row per relationship version, with `valid_from` and `valid_to` (exclusive, null while current).
- **Observation time, from our snapshots.** Entity attributes come only as each institution's current or last-known values. Their history is built the way Experiment 001 builds FCC ownership: an SCD Type 2 merge of each snapshot, with `valid_from` the date of the snapshot that showed the change and the source's own `D_DT_START` carried as an attribute. That history starts at our first load.

Keeping bronze snapshots also makes the source's own revisions visible: if the Fed back-dates or corrects a relationship between two files, the gold change table records it. This is the "bitemporal" story the dashboards can show.

**Backfilling entity attributes (phase 1b).** FDIC's History endpoint holds structure-change events per institution, with `CHANGECODE`, `EFFDATE`, `PROCDATE` and the acquiring, outgoing and surviving certificate numbers ([FDIC definitions](https://api.fdic.gov/banks/docs/history_properties.yaml)). It has no RSSD field, so events join through NIC's `ID_FDIC_CERT`. That seeds name, charter and location history for FDIC-insured institutions before our first snapshot, labelled `history_source = 'backfill_fdic'`, never mixed silently with observed rows. Holding companies and uninsured entities get no backfill.

**Top-tier holder.** For each entity and date range, the gold table `fact_top_holder` gives the top-tier entity that controls it. It is computed by walking direct (`RELN_LVL = 1`), controlling (`CTRL_IND = 1`) relationships upward, intersecting date ranges along the way, and keeping ancestors that have no controlling parent of their own over that range. Indirect (`RELN_LVL = 2`) rows are left out of the walk so paths are not counted twice. Where two top-tier entities control the same offspring at once, both rows are kept. A loop counts as a control cycle only when all its edges hold at the same time: a bank that controlled its holding company in one decade and was controlled by it later is not a cycle. For a true cycle, the edge that closes the loop is dropped for the overlapping dates only, and the entities are listed in the build report. *Inference to verify on real data:* this should match FDIC's `RSSDHCR` ("regulatory top-tier holding company") for current institutions; phase 1b adds that comparison as a check.

## 4. Architecture

```text
NIC zips (saved by hand) ──register──▶ raw/<date>/ + manifest.json
                                         │
                       bronze/ attributes, relationships, transformations
                               (every column as text; lineage: file, SHA-256, line)
                                         │  type, decode, validate, rejects
                       silver/ entity (current, one row per ID_RSSD)
                               entity_history_scd2 (observed)
                               relationship (source valid time)
                               transformation, rejects
                                         │
                       gold/   dim_entity (SCD2), dim_date
                               fact_ownership, fact_top_holder,
                               fact_structure_event, fact_entity_change
                                         │
                       BigQuery: banking_bronze (private), banking_silver, banking
```

**Bronze.** One table per file family, every column kept as delivered text, plus `snapshot_date`, `source_file`, `source_sha256`, `source_line` and `nic_file` (active, closed or branches for attributes). Nothing is corrected here.

**Silver.**
- `entity`: one row per `ID_RSSD` from the three attribute files, typed, with code descriptions, `status` (`active`, `closed` or `branch`), source dates and identifier crosswalks (FDIC certificate, OCC charter, NCUA, LEI). Phone, fax and email columns, if present, are dropped for every entity. Street address lines are kept only for depository institutions (charter types 200–340) and branches; for every other entity they are nulled, because a small holding company's address may be a home.
- `entity_history_scd2`: SCD Type 2 over snapshots. Tracked: legal name, entity type, charter type, primary federal regulator, BHC and FHC flags, status, city, state, termination reason, head office and FDIC certificate. Carried: `source_valid_from`.
- `relationship`: one row per relationship version, typed, `valid_from`/`valid_to` from the source, `is_current`.
- `transformation`: one row per event, with the code decoded.
- `rejects`: values that failed to parse, with table, column, line and reason.

**Gold (star).**
- `dim_entity`: from `entity_history_scd2`, one row per version, keyed by `entity_sk`, with `id_rssd` as the durable key. Join a fact to the version in force on a date with `id_rssd` and the date range.
- `fact_ownership`: one row per relationship version, with parent and offspring `id_rssd`, percent equity, control and level.
- `fact_top_holder`: entity, top-tier holder, depth, `valid_from`, `valid_to`.
- `fact_structure_event`: mergers, splits, sales and failures, with predecessor and successor.
- `fact_entity_change`: entity inserts, closures and attribute changes between consecutive snapshots, and relationship rows that appeared, ended or were revised.
- `dim_date`.

**Refresh.** NIC's files carry their refresh date; the pipeline refuses to merge a snapshot older than the last one. A scheduled job is deferred, as for Experiment 001, until the first real load checks out, and automated download may not be possible at all (section 2).

**Cost.** Five files of a few hundred thousand rows each are small. *Estimate, to measure:* well under 1 GiB per snapshot in BigQuery, inside the free 10 GiB of storage for the first year of monthly snapshots ([BigQuery pricing](https://cloud.google.com/bigquery/pricing)). Batch loads are free.

## 5. Phases

| Phase | Scope | Status |
|---|---|---|
| 1 | NIC: entities, entity history, ownership, top holder, structure events | Built on synthetic data in this PR |
| 1b | FDIC: institutions (crosswalk check, `RSSDHCR` comparison), history (attribute backfill), failures, branch coordinates | Not started |
| 2 | Call Reports, keyed on RSSD, with monthly amendment cycle in bronze | Not started |
| 3 | HMDA, lenders joined to the entity spine by LEI or RSSD | Not started; whether HMDA lenders carry keys that join cleanly is an open question in the shortlist |
| — | Visualization demos (consolidation over time, holding-company family trees, failures map), then the Public Datasets Program inquiry | After the first real load |

## 6. Dashboard test cases

1. Number of active banks by year, and the share controlled by the ten largest top-tier holders.
2. One holding company's family tree on any date, from `fact_top_holder` and `fact_ownership`.
3. Mergers and failures per year from `fact_structure_event`, with failure waves (1980s–90s, 2008–12, 2023) visible if NIC's history goes back that far.
4. A bank's ownership timeline: every top-tier holder it has had, with dates.

## First real load (2026-12-04 files, run locally on 2026-12-05)

Nothing was loaded into BigQuery. The five files were saved by hand and split to get past an upload limit, then rejoined.

| Table | Rows |
|---|---|
| Entities (active 62,149, closed 162,842, branches 174,126) | 399,117 |
| Relationship versions | 289,755 |
| Transformations | 59,274 |
| `fact_top_holder` | 705,791 |

No rows were rejected. Fixes the real files called for:
- `BHC_IND` and `FHC_IND` take a value 2 (an SLHC designated as an FHC, or a non-BHC that controls a grandfathered non-bank bank), so they are now integer codes with descriptions rather than booleans.
- `ACCT_METHOD` 0 and `CTRL_IND` 0 mean "not applicable".
- The relationship key includes `RELN_LVL`, as the dictionary specifies. A parent can hold a direct and an indirect stake from the same date; before this fix, 54 such rows were wrongly dropped as duplicates.
- Relationships now carry `REASON_TERM_RELN` (why control ended) and `OTHER_BASIS_IND`, both decoded.
- The top-holder walk now takes dates into account when it looks for cycles. Before this fix, 283 entities were flagged, mostly over reorganisations years apart. 131 are left. Most are pairs that report controlling each other over the same dates (69 such pairs, spread from the 1960s to 2020, most in the 2000s and 2010s). They are listed in the build report for review.

Checks:
- Current top holders match the known parents for JPMorgan Chase Bank, Bank of America, Wells Fargo Bank, Citibank, U.S. Bank and PNC Bank.
- Every entity with a current direct controlling parent has a current top holder, except 3 that sit on a true cycle.
- Street addresses appear only for depositories (all of them), branches, and one non-depository office. Holding companies have none.
- Two codes are not in the dictionary and stay undecoded: `CHTR_TYPE_CD` 370 (56 entities) and `EST_TYPE_CD` 4 (239 entities).

## Decisions

The owner accepted all six recommendations on 2026-12-04.

1. **Licence.** CC BY 4.0 on derived tables, crediting the Federal Reserve/FFIEC and FDIC, as Experiment 001 decided.
2. **Phase 1 scope.** NIC only (entities, ownership, top holder, events), with FDIC as phase 1b.
3. **Project and dataset names.** Project `computational-experiments`, datasets `banking_bronze`, `banking_silver`, `banking`.
4. **When silver and gold go public.** The same rule as Experiment 001: after the first real load checks out (row counts against the andenick guide's figures, rejects reviewed, top holders spot-checked against FDIC's `RSSDHCR`). Creating the datasets, loading them and granting public read each still wait for the owner's go-ahead at the time.
5. **Street addresses.** Street lines published only for banks and branches, as built.
6. **Research Ledger.** No ledger entry for now; this is a data build, not a hypothesis test.

## What this note did not verify

- The official NIC data dictionary, the full column lists, header format and date formats (ffiec.gov could not be downloaded from here; descriptions come from a third-party guide that cites the dictionary).
- How far back NIC's relationship and transformation histories go.
- Freshness of Google's `fdic_banks` tables.
- Terms of use for Call Reports and HMDA beyond the pages linked above.
- Whether FDIC's History events are complete enough to backfill names and charters, and the meaning of each `CHANGECODE` (the definitions file names the field but lists no values).
