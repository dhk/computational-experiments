# Publishing the FCC ASR corpus as a public BigQuery dataset

- **Experiment:** 001, incremental multiscale spatial density discovery ([Research Ledger #3](https://github.com/dhk/open-research-ledger/issues/3))
- **Request UUID:** `28a65f3b-9b12-4eb6-938e-7c12d6f82541`
- **Response UUID:** `3475190b-bcd6-4b7d-8c10-c9ea92d81e43`
- **Date:** 2026-12-04
- **Status:** research only. Nothing has been created, made public or paid for. Every action below that creates a resource, spends money or publishes data is listed under *Decisions for the owner*.

## Question

The owner wants the experiment's point corpus, the FCC Antenna Structure Registration (ASR) data, stored in BigQuery under a public licence. This note answers four questions: what licence the source carries and what we may declare, which mechanisms make a BigQuery dataset public and what each costs, how to keep it refreshed and reproducible, and what personal data must be removed first.

## Recommendation

1. **Publish a minimised points table, not the FCC files as delivered.** The experiment needs coordinates, stable identifiers and a few dates. The FCC entity records carry owners' and contacts' names, phone numbers, email and street addresses. Leave all of that out.
2. **Use a dataset-level IAM grant to `allAuthenticatedUsers`** (BigQuery Data Viewer) in a project with a billing account. It is the only route that works without a Google Cloud organization, costs nothing to operate at this data size, and makes anyone with a Google Cloud project pay for their own queries.
3. **Treat BigQuery as a distribution channel, not the benchmark engine.** Benchmarks must run on controlled hardware from a frozen, checksummed snapshot (DuckDB/Parquet locally, per the repository README). A live table that refreshes weekly cannot be the reproducibility anchor.
4. **Archive the exact raw FCC snapshot used for results somewhere immutable and citable**, preferably Zenodo (DOI, 50 GB per record), with the manifest committed to Git.
5. **Declare CC0-1.0 on our derived tables** and state that the underlying records are U.S. Government data with no known copyright, with an attribution line to the FCC.
6. Defer BigQuery sharing (Analytics Hub) listings and the Google Cloud Public Datasets Program until there is a reason for catalog discoverability, such as a published article.

## 1. Licensing and redistribution

**What the source is.** ASR public access files are published by the FCC Wireless Telecommunications Bureau as zipped, pipe-delimited files in three families: applications, registrations and FAA determinations. Complete files are named `c_tower.zip` (`r_` registrations, `a_` applications, `d_` determinations); daily files `c_tow_ddd.zip` contain only the previous day's new or modified records ([FCC, ULS Database Public Access Files](https://www.fcc.gov/sites/default/files/pubacc_asr_intro.pdf); [FCC, Public Access Files – Database Downloads](https://www.fcc.gov/wireless/data/public-access-files-database-downloads)).

**Copyright status.**

- Works of the U.S. Government are not eligible for copyright ([17 U.S.C. § 105](https://www.law.cornell.edu/uscode/text/17/105)).
- The FCC's own open-data catalog labels its Universal Licensing System entry "Public Domain U.S. Government" with licence `https://www.usa.gov/government-works` ([opendata.fcc.gov, FCC Universal Licensing System](https://opendata.fcc.gov/Wireless/FCC-Universal-Licensing-System-ULS-/x28i-i4z4); [opendata.fcc.gov/data.json](https://opendata.fcc.gov/data.json)). Data.gov's record for the ASR layer redistributed by DHS HIFLD carries the same licence URL ([catalog.data.gov, Antenna Structure Registrate](https://catalog.data.gov/dataset/antenna-structure-registrate)).
- I found no FCC page that states a licence for the ASR download files specifically. The FCC Website Notices page does not address copyright or reuse ([FCC, Website Notices](https://www.fcc.gov/website-notices)).
- *Inference, not legal advice:* ASR records are filed by structure owners rather than written by FCC employees, so § 105 alone may not cover every field. The records are, however, factual (coordinates, heights, dates, status codes), and facts are not copyrightable ([Feist Publications v. Rural Telephone, 499 U.S. 340 (1991)](https://www.law.cornell.edu/supremecourt/text/499/340)). Redistribution of a minimised factual extract carries low copyright risk.

**Attribution.** Not legally required, but the FCC asks that "proper credit be given" when its data is reused ([opendata.fcc.gov catalog text](https://opendata.fcc.gov/)). Use: *"Source: Federal Communications Commission, Antenna Structure Registration public access files, retrieved YYYY-MM-DD. Transformed by computational-experiments; not endorsed by the FCC."*

**Licence to declare.** CC0-1.0 on the derived tables. It adds no restriction on top of public-domain inputs, which a CC-BY licence would. Code stays MIT per the repository template.

## 2. Ways to make a BigQuery dataset public

| | A. IAM grant to `allAuthenticatedUsers` | B. BigQuery sharing public listing | C. Google Cloud Public Datasets Program |
|---|---|---|---|
| How | Add `allAuthenticatedUsers` as a reader on the dataset ([BigQuery dataset access controls](https://docs.cloud.google.com/bigquery/docs/dataset-access-controls)) | Create an exchange and listing; grant `analyticshub.viewer` and `analyticshub.subscriber` to `allAuthenticatedUsers`; turn on public discoverability ([Manage data exchanges](https://docs.cloud.google.com/bigquery/docs/analytics-hub-manage-exchanges)) | Google hosts the data in its public-data project ([BigQuery public datasets](https://docs.cloud.google.com/bigquery/public-data)) |
| Prerequisites | A project with billing enabled (sandbox tables expire after 60 days, see below) | The project **must have an associated organization and billing account** ([Manage listings](https://docs.cloud.google.com/bigquery/docs/analytics-hub-manage-listings)) | No self-serve application is documented; the only contact given is `bq-public-data@google.com` ([BigQuery public datasets](https://docs.cloud.google.com/bigquery/public-data)) |
| Who pays storage | Us | Us ("Publisher: data storage") ([Introduction to BigQuery sharing](https://docs.cloud.google.com/bigquery/docs/analytics-hub-introduction)) | Google ([BigQuery public datasets](https://docs.cloud.google.com/bigquery/public-data)) |
| Who pays queries | The project that runs the query ([Resource hierarchy](https://docs.cloud.google.com/bigquery/docs/resource-hierarchy)) | The subscriber ([Introduction to BigQuery sharing](https://docs.cloud.google.com/bigquery/docs/analytics-hub-introduction)) | The querying user, with 1 TiB/month free |
| Sharing fee | None | "No additional cost for managing data exchanges or listings" | None |
| Discoverability | Low: users need the fully qualified table name from our README or paper | Listed and searchable in the BigQuery sharing catalog; listing carries description, docs, provider and contacts | Highest: appears in `bigquery-public-data` and the Marketplace |
| Control | Full | Full; can also disable copy/export of shared data | Google decides inclusion, schema and refresh cadence |

**Organization policy.** Domain-restricted sharing (`iam.allowedPolicyMemberDomains`) blocks grants to `allUsers` and `allAuthenticatedUsers`. It is enforced by default for organizations created on or after 3 May 2024, and a public exception needs a tag-based custom policy ([Restrict identities with domain-restricted sharing](https://docs.cloud.google.com/organization-policy/restrict-domains)). A project under a personal Google account has no organization, so this policy does not apply to route A. Route B *requires* an organization, so choosing it means creating or using one (for example a Cloud Identity organization on `dhk.io`) and then adding that exception. *Inference:* the default policy would block B's `allAuthenticatedUsers` grants until the exception exists.

**Who can query under A.** Anyone signed in to Google with a Cloud project. The BigQuery sandbox gives such a user 1 TiB of query processing per month without a card ([BigQuery sandbox](https://docs.cloud.google.com/bigquery/docs/sandbox)), so the dataset is usable for free by others.

**Why not the sandbox for publishing.** In the sandbox, "all tables, views, and partitions automatically expire after 60 days" and storage is capped at a lifetime 10 GiB ([BigQuery sandbox](https://docs.cloud.google.com/bigquery/docs/sandbox)). A durable public dataset therefore needs billing enabled, which is an expenditure decision even if the expected bill is zero.

### Expected cost at realistic size

- **Source size.** On the FCC download page, the weekly complete ASR files created 28–29 Nov 2026 were 200.71 MB (applications), 36.14 MB (registrations) and 54.38 MB (FAA determinations), compressed ([FCC, Daily & Weekly Transaction Files](https://www.fcc.gov/uls/transactions/daily-weekly)). Uncompressed size is not yet measured: this environment's network proxy blocks direct downloads from fcc.gov, so Phase 1 will record it in the manifest.
- **Prices (US multi-region).** Active logical storage about $0.023 per GiB-month, long-term about $0.016; first 10 GiB of storage and 1 TiB of queries per month free; batch loading free ([BigQuery pricing](https://cloud.google.com/bigquery/pricing)).
- **Estimate.** A minimised points table (a few numeric and date columns per registration) is far smaller than the compressed registrations file. Even with a year of weekly snapshots kept, storage should remain inside the 10 GiB free tier, so the expected monthly bill is **$0**. If we also loaded the full raw files and kept them, each extra GiB above 10 costs about $0.023 per month. *This is an estimate until Phase 1 measures the real row count and table size.*
- **Our own queries.** The experiment runs in DuckDB locally, so BigQuery query volume should stay within the free 1 TiB.
- **Risk to avoid.** A public Cloud Storage bucket bills downloads to the bucket's project by default ([Requester Pays](https://docs.cloud.google.com/storage/docs/requester-pays)). Enabling Requester Pays fixes that but, by the rules on that page, makes requests without a billing project fail, which would break anonymous downloads (*inference*). Do not use a public bucket for raw file distribution.

## 3. Upkeep: refresh, versioning and provenance

**Source cadence.** The FCC publishes weekly complete files and daily transaction files of the previous day's new or modified records ([FCC, ULS Database Public Access Files](https://www.fcc.gov/sites/default/files/pubacc_asr_intro.pdf)). Status codes include granted, constructed, dismantled, cancelled and terminated ([FCC, Explanation of Codes Used in Tower Public Access Files](https://www.fcc.gov/sites/default/files/pubacc_asr_codes_data_elem.pdf)), so the daily files are a candidate source of *real* insert, relocate and delete events for the ledger's "replay actual changes if available" requirement. Whether they are complete enough for replay is a Phase 1 verification task.

**Pipeline (Phase 1 implements this).**

1. `data/acquire` downloads one weekly `r_tower.zip` (plus `d_tower.zip` if determinations are needed) and records URL, retrieval timestamp, HTTP `Last-Modified`, byte size and SHA-256.
2. Parse `RA` and `CO` with the FCC's published schema ([asr_sql_table_definitions_3.txt](https://www.fcc.gov/sites/default/files/asr_sql_table_definitions_3.txt)): pipe-delimited, no trailing separator. Convert degrees-minutes-seconds to decimal, validate ranges, flag nulls and duplicates, keep `unique_system_identifier` and `registration_number` as stable IDs.
3. Write Parquet plus `manifest.json` (source checksums, row counts, exclusions, code and dependency versions). Commit the manifest only; Parquet and raw zips stay out of Git per the README.
4. Load to BigQuery with a batch load job (free).

**BigQuery layout.** Dataset `fcc_asr` in the `US` multi-region:

- `registration_points`: one partition per `snapshot_date`, appended weekly, so any past corpus can be queried as of a date.
- `snapshot_manifest`: one row per snapshot with source SHA-256, row counts and pipeline commit.
- Table snapshots store only bytes that differ from the base table ([Introduction to table snapshots](https://docs.cloud.google.com/bigquery/docs/table-snapshots-intro)), but a full weekly reload rewrites every byte (*inference*), so date partitions are simpler and cost about the same.

**Refresh automation.** Do not automate yet. The experiment needs one frozen corpus; a scheduled refresh adds credentials in CI (a GitHub Actions secret or workload identity federation) for no experimental benefit. Revisit once results are pinned.

**Immutable archive.** BigQuery is mutable and owner-controlled, so it cannot be the citation of record. Zenodo accepts up to 50 GB per record and issues DOIs ([Zenodo size limits](https://support.zenodo.org/help/en-gb/1-upload-deposit/80-what-are-the-size-limitations-of-zenodo)); depositing the exact raw zips and Parquet used for results gives the paper a stable reference. GitHub Releases is a fallback for files under 2 GiB each ([About releases](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases)).

## 4. Personal data

The FCC's ASR schema ([asr_sql_table_definitions_3.txt](https://www.fcc.gov/sites/default/files/asr_sql_table_definitions_3.txt)) contains:

- **`EN` (entities):** entity name, first name, middle initial, last name, phone, fax, email (`internet_address`), street address, PO box, city, state, ZIP, attention line, FRN. Entity type code `I` means the owner is an individual ([FCC code definitions](https://www.fcc.gov/sites/default/files/pubacc_asr_codes_data_elem.pdf)).
- **`RA` (registration):** signer first, middle and last name and title (two sets), plus structure street address.
- **`DE` (FAA determinations):** business name and first and last name.
- **`RE`, `SC`, `RS`:** free-text remarks, which may contain names (*not verified*).

The FCC already publishes these fields, but republishing them in a second, query-friendly public dataset widens access for no experimental purpose; the ledger issue declares registration semantics out of scope. The owner's coordination protocol also says to keep sensitive personal data out of unauthorised external systems.

**Publish only:** `unique_system_identifier`, `registration_number`, `status_code`, `date_entered`, `date_constructed`, `date_dismantled`, `structure_type`, `height_of_structure`, `overall_height_above_ground`, `structure_state_code`, `county_code`, coordinate type, decimal latitude and longitude, and `snapshot_date`.

**Exclude entirely:** all of `EN`, all signature fields in `RA`, `structure_street_address`, all names in `DE`, and all free-text remark tables.

## Decisions for the owner

1. **Billing.** Approve enabling billing on a Google Cloud project (which account and project ID). Expected cost $0/month; suggest a $5 budget alert.
2. **Access route.** A (`allAuthenticatedUsers` grant, no organization needed; recommended) or B (catalog listing, requires a Cloud organization and a domain-restricted-sharing exception).
3. **Minimisation.** Confirm dropping every personal-data field listed in section 4.
4. **Licence.** Confirm CC0-1.0 for the derived tables, or choose CC-BY-4.0 if attribution must be enforceable.
5. **Publishing.** Approve making the dataset public (this is an external publication).
6. **Raw archive.** Approve a Zenodo deposit with DOI (also an external publication), or keep raw snapshots private with only the manifest public.
7. **Later, optional.** Whether to contact the Public Datasets Program after findings are published.

## What this note did not verify

- Uncompressed size and row counts of the ASR files (fcc.gov downloads were blocked from this environment).
- Whether daily transaction files capture every change needed for replay.
- Whether DHK's Google account already sits under a Cloud organization with domain-restricted sharing enforced.
