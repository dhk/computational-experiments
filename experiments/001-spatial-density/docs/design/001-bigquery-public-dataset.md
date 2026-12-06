# Publishing the FCC ASR corpus as a public BigQuery dataset

- **Experiment:** 001, incremental multiscale spatial density discovery ([Research Ledger #3](https://github.com/dhk/open-research-ledger/issues/3))
- **Request UUID:** `28a65f3b-9b12-4eb6-938e-7c12d6f82541`
- **Response UUID:** `3475190b-bcd6-4b7d-8c10-c9ea92d81e43`
- **Date:** 2026-12-04 (revised the same day after the owner's direction and decisions)
- **Status:** architecture approved by the owner ("include all data"; ownership and status as SCD Type 2 dimensions; medallion with a star schema). On 2026-12-04 the owner also decided: billing on (switched on by the owner), silver and gold public after the first real load checks out, individuals' contact details kept only in bronze, which stays private, and CC BY 4.0 for the derived tables. Nothing has been made public yet. See *Decisions*.

## Question

The owner wants the experiment's point corpus, the FCC Antenna Structure Registration (ASR) data, stored in BigQuery under a public licence, with **every field** kept and with **ownership and status tracked as SCD Type 2 dimensions**. This note covers licensing, how a BigQuery dataset is made public and what it costs, the data architecture, whether history can be backfilled, how Google's Public Datasets Program accepts datasets, and the extra care that republishing contact fields needs.

## Recommendation

1. **Medallion layers with a star schema in gold. No snowflake.** Bronze mirrors every FCC record type and field as delivered. Silver types and cleans them and holds the SCD2 ownership and status histories. Gold is a star: two fact tables and denormalised dimensions. Medallion and star/snowflake answer different questions (how data moves vs. how the serving layer is shaped), so this is one choice, not three. Section 3 explains.
2. **Run the transforms locally in DuckDB and batch-load all three layers to BigQuery as Parquet.** Batch loads are free, the same code feeds the experiment's local benchmarks, and the pipeline is testable offline. BigQuery is the distribution channel, not the compute engine and not the reproducibility anchor.
3. **History starts at our first load, plus a partial backfill from the applications file.** The FCC publishes no archive of past weekly snapshots that I could find. Section 4 explains what can and cannot be reconstructed.
4. **Self-host now, and ask the Public Datasets Program in parallel.** Self-hosting at this size should cost about nothing. Acceptance into the program is at Google's discretion and has no self-serve form (section 5).
5. **Use a dataset-level IAM grant to `allAuthenticatedUsers`** (BigQuery Data Viewer) on silver and gold only, in a project with billing. It needs no Google Cloud organization and makes each user pay for their own queries. `fccasr bq-public` prints the grants (BigQuery DCL `GRANT ... ON SCHEMA`).
6. **Keep contact details in bronze only, and keep bronze private** (decided by the owner). Silver and gold carry owner names, entity type, city, state and FRN, but no phone, fax, email, street address, PO box, ZIP or attention line. Run a takedown process from day one.
7. **Archive the exact raw FCC snapshots used for results on Zenodo** (DOI, 50 GB per record) when the results are written up, with only the manifest in Git. Deferred until then.
8. **License the derived tables CC BY 4.0** (decided by the owner), with a credit line to the FCC as the source.

## 1. Licensing and redistribution

**What the source is.** ASR public access files are zipped, pipe-delimited `xx.dat` files in three families. Complete files are `r_tower.zip` (registrations: RA, EN, CO, RE, SC, HS), `a_tower.zip` (applications: the same plus RS, EC, AT) and `d_tower.zip` (FAA determinations: DE, DP, DR). Complete files are created on Sunday mornings; daily files `c_tow_ddd.zip` hold the previous day's new or modified records ([FCC, ULS Database Public Access Files](https://www.fcc.gov/sites/default/files/pubacc_asr_intro.pdf)). The column layout is published as SQL DDL ([asr_sql_table_definitions_3.txt](https://www.fcc.gov/sites/default/files/asr_sql_table_definitions_3.txt)) and the code meanings as a table ([Explanation of Codes Used in Tower Public Access Files](https://www.fcc.gov/sites/default/files/pubacc_asr_codes_data_elem.pdf)).

**Copyright status.**

- Works of the U.S. Government are not eligible for copyright ([17 U.S.C. § 105](https://www.law.cornell.edu/uscode/text/17/105)).
- The FCC's open-data catalog labels its Universal Licensing System entry "Public Domain U.S. Government" with licence `https://www.usa.gov/government-works` ([opendata.fcc.gov, FCC Universal Licensing System](https://opendata.fcc.gov/Wireless/FCC-Universal-Licensing-System-ULS-/x28i-i4z4)). Data.gov's record for the ASR layer redistributed by DHS HIFLD carries the same licence URL ([catalog.data.gov](https://catalog.data.gov/dataset/antenna-structure-registrate)).
- I found no FCC page that states a licence for the ASR download files specifically.
- *Inference, not legal advice:* ASR records are filed by structure owners, so § 105 alone may not cover every field. Most fields are facts (coordinates, heights, dates, codes), and facts are not copyrightable ([Feist v. Rural Telephone, 499 U.S. 340 (1991)](https://www.law.cornell.edu/supremecourt/text/499/340)). Free-text remarks are the least clear-cut part.

**Attribution.** The FCC asks that "proper credit be given" ([opendata.fcc.gov](https://opendata.fcc.gov/)). Use: *"Source: Federal Communications Commission, Antenna Structure Registration public access files, retrieved YYYY-MM-DD. Transformed by computational-experiments; not endorsed by the FCC."*

**Licence to declare.** CC BY 4.0 on the derived tables in silver and gold (the owner's choice; I had recommended CC0 because the source facts are public domain and attribution is hard to enforce). The licence covers the derived dataset, not the FCC's public domain facts. Credit line, in each public dataset's description: *"Dave Holmes-Kinsella (github.com/dhk/computational-experiments), from the Federal Communications Commission Antenna Structure Registration public access files."* Code is MIT.

## 2. Ways to make a BigQuery dataset public, and cost

| | A. IAM grant to `allAuthenticatedUsers` | B. BigQuery sharing public listing | C. Google Cloud Public Datasets Program |
|---|---|---|---|
| How | Add `allAuthenticatedUsers` as a reader on the dataset ([dataset access controls](https://docs.cloud.google.com/bigquery/docs/dataset-access-controls)) | Exchange and listing; grant `analyticshub.viewer` and `analyticshub.subscriber` to `allAuthenticatedUsers` ([Manage data exchanges](https://docs.cloud.google.com/bigquery/docs/analytics-hub-manage-exchanges)) | Google hosts a copy in `bigquery-public-data` ([BigQuery public datasets](https://docs.cloud.google.com/bigquery/public-data)) |
| Prerequisites | A project with billing (sandbox tables expire after 60 days) | The project **must have an organization and a billing account** ([Manage listings](https://docs.cloud.google.com/bigquery/docs/analytics-hub-manage-listings)) | Google's acceptance (section 5) |
| Who pays storage | Us | Us ([Introduction to BigQuery sharing](https://docs.cloud.google.com/bigquery/docs/analytics-hub-introduction)) | Google |
| Who pays queries | The querying project ([Resource hierarchy](https://docs.cloud.google.com/bigquery/docs/resource-hierarchy)) | The subscriber | The querying user, 1 TiB/month free |
| Discoverability | Low: users need the table name from our README | Searchable catalog listing | Highest |

**Organization policy.** Domain-restricted sharing blocks grants to `allAuthenticatedUsers` and is enforced by default for organizations created on or after 3 May 2024 ([domain-restricted sharing](https://docs.cloud.google.com/organization-policy/restrict-domains)). A project under a personal Google account has no organization, so route A is unaffected. Route B requires an organization and then a tag-based exception.

**Why not the sandbox.** Sandbox tables "automatically expire after 60 days" and storage is capped at 10 GiB ([BigQuery sandbox](https://docs.cloud.google.com/bigquery/docs/sandbox)). A durable dataset needs billing, which is an expenditure decision even if the bill is zero.

**Expected cost with every field kept.**

- Compressed weekly files on 28–29 Nov 2026: applications 200.71 MB, registrations 36.14 MB, determinations 54.38 MB ([FCC, Daily & Weekly Transaction Files](https://www.fcc.gov/uls/transactions/daily-weekly)). Uncompressed sizes are unmeasured because this environment's proxy blocks fcc.gov downloads; the acquisition manifest records them on the first run.
- Prices (US multi-region): active logical storage about $0.023 per GiB-month, long-term about $0.016; first 10 GiB of storage and 1 TiB of queries per month free; batch loads free ([BigQuery pricing](https://cloud.google.com/bigquery/pricing)).
- *Estimate:* bronze holds one copy of each weekly snapshot. If one snapshot of all three families is roughly 1–3 GB uncompressed in BigQuery's logical bytes (a guess from the compressed sizes above, to be measured), a year of weekly snapshots is 50–150 GB, or about **$1–3 per month** after the free 10 GiB, falling as partitions age into long-term pricing. Keeping bronze partitions for the latest snapshot plus monthly snapshots cuts that by about 75%. Silver and gold are much smaller than bronze. Our own queries stay in DuckDB.
- **Risk to avoid.** A public Cloud Storage bucket bills downloads to its owner ([Requester Pays](https://docs.cloud.google.com/storage/docs/requester-pays)). Do not distribute raw files from a public bucket; use Zenodo.

## 3. Architecture: medallion layers, star schema in gold

**Medallion and star are different axes.** Medallion (bronze, silver, gold) says how data is refined and where each guarantee is made. Star versus snowflake says how the serving layer is modelled. The usual pairing, and the one approved here, is medallion for the pipeline and a star for gold.

**Why star, not snowflake.** A snowflake normalises dimensions into sub-dimensions (structure type, county, status code tables). That saves storage in row stores. In BigQuery, storage is columnar and cheap, repeated low-cardinality strings compress well, and every extra join costs bytes scanned and query complexity for public users. BigQuery's own guidance favours denormalised schemas and nested fields over many joins ([BigQuery schema design: denormalize](https://cloud.google.com/bigquery/docs/best-practices-performance-nested)). Code descriptions are therefore folded into the dimensions.

```text
FCC zips ──acquire──▶ raw/ + manifest.json
                         │
                    bronze/ (every record type, every field, as text)
                         │  type, clean, dedupe, DMS→decimal
                    silver/ registration, coordinate, entity, remarks, history,
                            determination (typed)
                            owner_history_scd2, status_history_scd2
                         │
                    gold/   dim_structure, dim_owner (SCD2), dim_status (SCD2),
                            dim_date, fact_registration_snapshot,
                            fact_registration_change
                         │
                    BigQuery: fcc_wireless_bronze, fcc_wireless_silver, fcc_wireless (gold)
```

**Bronze.** One table per FCC record type (RA, EN, CO, RE, SC, HS, RS, EC, AT, DE, DP, DR), and per family where a type appears in both registrations and applications. Every field is kept as the original text, plus lineage columns: snapshot date, source family, source file SHA-256 and line number, and an `_extra_fields` column that preserves any trailing fields the FCC adds after the published DDL. Partitioned by snapshot date. Nothing is dropped or corrected here, so any later fix can be replayed.

**Silver.** Typed tables keyed on `unique_system_identifier` and `registration_number`: dates parsed, coordinates converted from degrees-minutes-seconds to signed decimal degrees, codes validated against the FCC code table, and current-version rows selected (`archive_flag_code = 'C'`). Rows that fail validation go to a rejects table with a reason instead of disappearing. Silver also holds the two SCD2 histories:

- **Ownership:** the `EN` row with contact type `O` (owner) per registration. Tracked attributes: entity name, first and last name, entity type code, FRN, city and state. Contact fields stay in bronze, so a phone or email change alone does not open a version.
- **Status:** the `RA` status code per registration, with the source's own business dates (`date_action`, `date_constructed`, `date_dismantled`) carried as attributes.

Each SCD2 row has `valid_from`, `valid_to` (exclusive, null while current), `is_current`, an attribute hash, and `history_source` (`observed` from a weekly snapshot, or `backfill_application`). `valid_from` is the date we observed the change, not the FCC's business date, because the snapshot is the only thing we can verify. The business date travels as an attribute, so analyses can use either. A registration that disappears from a complete file has its current row closed; if it returns, a new row opens.

**Gold (star).**

- `fact_registration_snapshot`: one row per registration per snapshot date. Foreign keys to `dim_structure`, `dim_owner` and `dim_status` as of that date, plus decimal latitude and longitude and the height measures. This is the experiment's point corpus at any date.
- `fact_registration_change`: one row per detected change between consecutive snapshots: `insert`, `delete`, `relocate` (coordinates moved), `status_change` and `owner_change`, with before and after values. This is the source for the ledger's "replay actual changes if available" requirement.
- `dim_structure` (current attributes, SCD1), `dim_owner` (SCD2), `dim_status` (SCD2, code description folded in), `dim_date`.
- FAA determinations stay in silver for now; gold links them through `faa_study_number` on `dim_structure` when a use appears.

**Where it runs.** DuckDB builds all three layers from local files; `bigquery/` holds generated DDL and a load command that defaults to a dry run, targeting project `computational-experiments` with datasets `fcc_wireless_bronze`, `fcc_wireless_silver` and `fcc_wireless` (gold; named `fcc_asr_bronze`, `fcc_asr_silver` and `fcc_asr` until December 2026, when ULS joined them). The implementation is in #3. No script creates datasets or grants access.

## 4. Backfilling SCD2 history

**No archive of past snapshots.** The FCC download pages offer the current complete files and the last week of daily files ([FCC, Public Access Files – Database Downloads](https://www.fcc.gov/wireless/data/public-access-files-database-downloads); [FCC, Daily & Weekly Transaction Files](https://www.fcc.gov/uls/transactions/daily-weekly)). I found no FCC archive of earlier weekly files. The Internet Archive may hold copies, but this environment cannot reach archive.org, so that is unchecked.

**What the current files can reconstruct.** *(Inference from the published schema and codes; verify on the first real download.)*

- **Ownership:** the applications file keeps one `RA` row per application with `application_purpose`, `status_code` and dates, and an `EN` owner row per application ([schema](https://www.fcc.gov/sites/default/files/asr_sql_table_definitions_3.txt); [codes](https://www.fcc.gov/sites/default/files/pubacc_asr_codes_data_elem.pdf)). Purpose `OC` is "Ownership change". Ordering granted applications for a registration by action date gives a sequence of owners, which can seed SCD2 rows tagged `backfill_application`.
- **Status:** the same application rows give dated events: `NE` (new registration), `NT` (constructed), `DI` (dismantled), `CA` (cancelled). The `HS` table holds a dated history description per registration and application, whose wording has to be inspected before it can be parsed.
- **Version flags:** `RA.archive_flag_code` (`C` current, `A` archive) and `version` suggest archived versions may appear in the files. Whether they do in practice is unverified.

**Limits.** Backfilled history only covers changes that went through an application. Administrative updates (`AU`) and edits made without one, and the exact contact details at past dates, may be missing. Backfilled rows will be labelled, never mixed silently with observed ones. From the first load onward, history is complete at weekly grain; adding the daily files would make it daily.

## 5. Google Cloud Public Datasets Program

- **What it is.** Google "pays for the storage of these datasets"; users pay only for their queries beyond the free tier ([BigQuery public datasets](https://docs.cloud.google.com/bigquery/public-data)).
- **How to get in.** There is no application form. The BigQuery page gives `bq-public-data@google.com`; the Cloud datasets page says "If there is a public dataset you would like to see onboarded, please contact public-data-help@google.com" ([Google Cloud datasets](https://cloud.google.com/datasets)).
- **What Google looks for.** The program "works with public data providers to store copies of high-value, high-demand public datasets", with a stated interest in geospatial data that supports BigQuery GIS ([Google Cloud blog, Aug 2018](https://cloud.google.com/blog/products/data-analytics/expanding-our-public-datasets-geospatial-and-ml-based-analytics)). Onboarded datasets are maintained through Google's pipelines repository ([GoogleCloudPlatform/public-datasets-pipelines](https://github.com/GoogleCloudPlatform/public-datasets-pipelines)).
- **Our case.** ASR is national, geospatial, weekly-refreshed and public domain, which fits the stated interest. Weaknesses: we are not the data provider, and demand is unproven. Acceptance is Google's decision and timing. A draft inquiry for the owner to send is in `docs/outreach/001-public-datasets-program-inquiry.md`.
- **If accepted,** Google decides schema and refresh. Our self-hosted copy would remain the experiment's own record.

## 6. Extra care for contact fields

Including all data means republishing, among other things:

- **`EN`:** names, phone, fax, email (`internet_address`), street address, PO box, city, state, ZIP, attention line and FRN, for owners, representatives and assignors. Entity type `I` marks individuals ([codes](https://www.fcc.gov/sites/default/files/pubacc_asr_codes_data_elem.pdf)).
- **`RA`:** names and titles of signers (two sets).
- **`DE`:** business, first and last names.
- **`RE`, `SC`, `RS`, `DR`:** free text that may contain names or numbers (unverified).

The FCC itself publishes these: Form 854 records "are publicly available and routinely used" under the Privacy Act, while taxpayer identification numbers and material granted confidential treatment under 47 CFR 0.459 are "not available for public inspection" ([Federal Register, 14 July 2021, OMB 3060-0139](https://www.federalregister.gov/documents/full_text/html/2021/07/14/2021-14937.html)). Republishing is therefore lawful in my reading, but it is not free of consequence:

1. **SCD2 keeps what the FCC no longer shows.** When an individual updates a phone or address, the FCC's files show only the new value. Our ownership history keeps the old one indefinitely in a public, queryable table. That is the main new exposure this design creates.
2. **Query-friendly copies widen access.** A SQL-accessible table of individuals' contact details is easier to harvest than a zip of pipe files.
3. **Corrections and takedowns.** Someone may ask us to remove their details, or the FCC may redact a record (for example after a 0.459 confidentiality grant). We need a documented route: a contact in the dataset description, and a pipeline step that suppresses listed `unique_system_identifier` values in every layer, including history.
4. **No enrichment.** Never join contact data with other sources.
5. **Keep the FRN and nothing more.** The FRN is public; the TIN behind it is not, and is not in the files.

**Decided handling (owner, 2026-12-04):** contact details stay only in bronze, which stays private. Silver drops the `EN` phone, fax, email, street address, PO box, ZIP and attention columns for every entity, not only type `I`, because the type is self-reported and a company's listed contact is often a named person's line. Silver also drops any `EN` record with more fields than its layout, since a stray separator would shift a phone or email into a published column; such records are counted in `rejects` without their values. This removes risks 1 and 2 for the published layers. Names, city, state and FRN stay, since they identify the owner. Signer names in `RA` and names in `DE` also stay in silver, as the FCC publishes them; gold leaves them out. Free text in `RE`, `SC`, `RS` and `DR` is published as delivered and remains unverified for embedded contact details.

## 7. Upkeep and provenance

1. **Acquire** a weekly `r_tower.zip`, `a_tower.zip` and `d_tower.zip`; record URL, retrieval time, HTTP `Last-Modified`, size and SHA-256 in `manifest.json`.
2. **Bronze, silver, gold** are rebuilt deterministically from the raw zips for one snapshot date; SCD2 merges are append-only and refuse snapshots older than the latest one already merged.
3. **Load** to BigQuery with batch load jobs: datasets `fcc_wireless_bronze`, `fcc_wireless_silver` and `fcc_wireless` (gold; named `fcc_asr_bronze`, `fcc_asr_silver` and `fcc_asr` until December 2026, when ULS joined them) in `US`, partitioned by snapshot date where it applies.
4. **No scheduled refresh yet.** The experiment needs one frozen corpus; a schedule adds CI credentials for no experimental benefit.
5. **Archive** the raw zips used for results on Zenodo ([size limits](https://support.zenodo.org/help/en-gb/1-upload-deposit/80-what-are-the-size-limitations-of-zenodo)).

## Decisions for the owner

Decided by the owner on 2026-12-04:

1. **Project and billing.** Project `computational-experiments`; datasets created private; billing switched on by the owner. Expected cost $1–3/month with full bronze history; a $10 budget alert is still suggested.
2. **Publishing.** Silver and gold become public (route A) after the first real load checks out. Bronze stays private.
3. **Contact details.** Kept only in bronze (section 6).
4. **Licence.** CC BY 4.0 on the derived tables, crediting the FCC.
5. **Raw archive.** Zenodo deposit deferred until the results are written up.
6. **Public Datasets Program.** The drafted inquiry is on hold until there are visualization demos of the data.

Still open: whether to set a budget alert.

## What this note did not verify

- Uncompressed sizes, row counts, the date format inside the `.dat` files, and whether records contain embedded line breaks (fcc.gov downloads were blocked here; the parser handles both cases).
- Whether archived `RA` versions actually appear in the files, and the wording of `HS` descriptions.
- Whether the Internet Archive holds past weekly files.
- Whether DHK's Google account sits under a Cloud organization.
