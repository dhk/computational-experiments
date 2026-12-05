# An integrated, public NDC drug dataset in BigQuery

- **Experiment:** 002, NDC–CMS drug crosswalk. [Research Ledger #4](https://github.com/dhk/open-research-ledger/issues/4).
- **Request UUID:** `6adc60b8-bf84-494b-96df-079f483c89ea`
- **Response UUID:** `4a4c11a2-2ebf-410b-bb02-d5abdd811c2a`
- **Date:** 2026-12-05
- **Status:** decisions approved by the owner on 2026-12-05. Pipeline built and tested on made-up files only. No Google Cloud resource has been created, and nothing has been made public.

## Question

The owner wants an integrated view of drugs keyed on the National Drug Code (NDC): products, packaging, ingredients, therapeutic classes, and the CMS files that price and pay for them. Purposes, in his words: partly a public service, to host on Google's public datasets, and to test dashboards. It should follow the conventions settled for Experiment 001 ([design](../../../001-spatial-density/docs/design/001-bigquery-public-dataset.md)): medallion layers, a star schema in gold, SCD Type 2 for slowly changing attributes, weekly snapshots kept, a private bronze layer, public silver and gold under CC BY 4.0 crediting the source agencies, and Public Datasets Program outreach held until there are visualization demos.

This note covers which sources are authoritative, which of them may be republished, how they join, the NDC format problem, what BigQuery's public datasets already hold, the proposed tables, and dashboard test cases.

## Recommendation

1. **Make the FDA NDC Directory the spine, with FDA's NSDE file for history.** The Directory is the only authoritative list of every listed NDC, but it drops a record once its marketing end date passes, so weekly snapshots plus NSDE's marketing-end and inactivation dates are what make history possible (section 1).
2. **Use RxNorm's Current Prescribable Content, not the full RxNorm release.** It is public domain and needs no UMLS licence. The full release needs a UMLS licence and carries proprietary sources that must not be republished (section 2).
3. **Classify with FDA's pharmacologic classes first, MED-RT second. Leave ATC and USP out of the public layers.** FDA's Established Pharmacologic Class (EPC) and related classes ship inside the NDC and SPL data. WHO's ATC terms forbid commercial redistribution and modification, which CC BY 4.0 would allow; USP states no licence for its Medicare Model Guidelines (section 3).
4. **Bring in four CMS files in phase 1: NADAC, the ASP payment limits with their NDC–HCPCS crosswalk, and the Medicaid Drug Rebate Program product file.** Medicaid State Drug Utilization Data was added to phase 1 on 2026-12-05 (section 4); Part D formulary files stay in phase 2. **Drop CPT-coded rows from the public layers**, because the AMA's licence forbids redistributing CPT (section 4).
5. **Key everything on an 11-digit, unhyphenated `ndc11`,** derived only from hyphenated NDCs, and carry a forward-compatible `ndc12` for FDA's 12-digit format, which takes effect on 7 March 2033 (section 5).
6. **Don't duplicate what Google already hosts.** Google announced RxNorm and HCPCS Level II as BigQuery public datasets in 2017, but their freshness is unverified from here. Check with the query in section 6 before the build; this dataset's value is the NDC-centred integration, not a second copy of RxNorm.
7. **Same architecture and tooling as Experiment 001**: DuckDB builds bronze, silver and gold locally as Parquet; batch loads to project `computational-experiments`, datasets `ndc_bronze` (private), `ndc_silver` and `ndc` (gold, public after the first load checks out).

## 1. FDA sources: the NDC spine

**NDC Directory.** FDA publishes the Directory as text and Excel zips, plus separate files for unfinished drugs, compounded drugs and excluded drugs, and says it "is updated daily" ([FDA, National Drug Code Directory](https://www.fda.gov/drugs/drug-approvals-and-databases/national-drug-code-directory)). The text zip holds a product file and a package file joined on `PRODUCTID` ([product file definitions](https://www.fda.gov/drugs/drug-approvals-and-databases/ndc-product-file-definitions); [package file definitions](https://www.fda.gov/drugs/drug-approvals-and-databases/ndc-package-file-definitions)).

- **Product fields:** `PRODUCTNDC` (labeler and product segments, hyphenated), product type, proprietary and non-proprietary names, dosage form, route, marketing start and end dates, marketing category (NDA, ANDA, BLA, OTC monograph, unapproved), application number, labeler name, substance names (UNII preferred terms), strength numbers and units, `PHARM_CLASSES`, DEA schedule, `NDC_EXCLUDE_FLAG` and `LISTING_RECORD_CERTIFIED_THROUGH`. Names, routes, substances and strengths are multi-valued.
- **Package fields:** `NDCPACKAGECODE` (all three segments, hyphenated), package description (multi-level packages concatenated, such as "4 BOTTLES in 1 CARTON/100 TABLETS in 1 BOTTLE"), marketing dates, exclude flag and sample flag.
- **What it leaves out.** No animal drugs, blood products, contract-manufactured drugs, or kit components not marketed alone. Records are removed once their marketing end date is reached; removed products move to the excluded files with flag `E` (no response to correction requests), `U` (certification expired), `I` (inactivated by FDA) or `D` (discontinued by the firm).
- **Caveats to publish with the data.** FDA states that inclusion "does not indicate that FDA has verified the information," that an NDC "does not in any way denote FDA approval," and that inclusion "does not mean a product is covered or eligible for reimbursement" ([FDA](https://www.fda.gov/drugs/drug-approvals-and-databases/national-drug-code-directory)). Each public dataset description should repeat this.

**NSDE (Comprehensive NDC SPL Data Elements File).** Generated daily from SPL submissions. It carries `NDC11` already transformed with the NCPDP algorithm, marketing start and end dates per package, FDA inactivation and reactivation dates, and an NCPDP billing unit (GM, ML or EA) ([FDA, NSDE](https://www.fda.gov/industry/structured-product-labeling/nsde)). Its inactivation fields suggest it keeps inactivated listings, which the Directory drops; that is unverified until the first download. **Use:** a cross-check on our own NDC normalisation, the billing unit for price comparisons, and a backfill source for package status history.

**DailyMed SPL mapping files** (NLM). `rxnorm_mappings.zip` maps each SPL Set ID and version to RxCUIs; `pharmacologic_class_mappings.zip` maps SPL Set IDs to FDA pharmacologic class indexing files ([DailyMed, mapping files](https://dailymed.nlm.nih.gov/dailymed/spl-resources-all-mapping-files.cfm); [column definitions](https://dailymed.nlm.nih.gov/dailymed/app-support-mapping-files.cfm)). The full SPL label archive is phase 2: it is large, and the NDC and NSDE files already carry the structured fields this design needs.

**openFDA.** openFDA republishes the NDC Directory as JSON, updated daily ([openFDA NDC](https://open.fda.gov/apis/drug/ndc)), and states that its data is public domain under CC0 1.0 ([openFDA licence](https://open.fda.gov/license)). Use the FDA zips as the source of record, because they are what FDA itself publishes, and cite openFDA's statement as FDA's licence position (section 7).

## 2. RxNorm: names, ingredients and the drug hierarchy

**Use the Current Prescribable Content subset.** It holds the active RxNorm normalised names, RxCUIs, attributes (including NDCs and UNIIs) and relationships, built from RxNorm's own content, FDA SPL (`SAB=MTHSPL`) and a small amount of CMS data. NLM says it "provides this subset without any licensing restrictions," that no UMLS login is needed, and labels it "No license required; public domain." It is released monthly, with weekly SPL updates; it excludes data from First Databank, Micromedex and other commercial providers, foreign-only and veterinary-only drugs ([NLM, Current Prescribable Content](https://sites.wip.nlm.nih.gov/research/umls/rxnorm/docs/prescribe.html); [RxNorm files](https://www.nlm.nih.gov/research/umls/rxnorm/docs/rxnormfiles.html)).

**Why not the full release.** Downloading it needs a UMLS licence, and it includes sources with UMLS source restriction levels above 0: Multum (level 1), Gold Standard, FDB MedKnowledge and Micromedex RED BOOK (level 3) ([RxNorm technical documentation, §3.1](https://www.nlm.nih.gov/research/umls/rxnorm/docs/techdoc.html); [RxNorm terms of service](https://www.nlm.nih.gov/research/umls/rxnorm/docs/termsofservice.html)). Their NDCs sit in `RXNSAT` alongside the public ones, so a careless load of the full release would republish proprietary data.

**NDCs in RxNorm.** Source-asserted NDCs are stored in `RXNSAT` with `ATN='NDC'` in each source's own format; NLM's normalised copies have `SAB='RXNORM'` and use "the 11 digit, no dashes HIPAA format." Obsolete NDCs are not normalised ([techdoc §6.0](https://www.nlm.nih.gov/research/umls/rxnorm/docs/techdoc.html)). We take only `SAB='RXNORM'` NDC rows from the prescribable subset.

**Obligations.** NLM's own names and codes are public domain, but republishers must keep the data current or say clearly that it isn't, credit NLM with its standard statement, and not imply endorsement ([RxNorm terms of service](https://www.nlm.nih.gov/research/umls/rxnorm/docs/termsofservice.html); [NLM download terms](https://www.nlm.nih.gov/databases/download/terms_and_conditions.html)). Each RxNorm-derived table therefore carries its release date, and the dataset description carries NLM's statement.

**Not the API for bulk loads.** RxNav allows 20 requests per second per IP and points high-volume users to RxNav-in-a-Box ([RxNav terms](https://lhncbc.nlm.nih.gov/RxNav/TermsofService.html)). The files make the API unnecessary for this pipeline.

## 3. Therapeutic classification

| System | Owner | What it gives | Republish under CC BY 4.0? | Proposal |
|---|---|---|---|---|
| FDA pharmacologic classes (EPC, MoA, PE, CS) | FDA | Class per active ingredient, carried in `PHARM_CLASSES` and the DailyMed class mappings | Yes: FDA data; openFDA states CC0 ([licence](https://open.fda.gov/license)) | **Phase 1, primary** |
| MED-RT | VA, distributed through NCI EVS | Successor to NDF-RT; monthly; FDA EPC concepts plus `may_treat`, `may_prevent` and `CI_with` links to MeSH diseases ([MED-RT documentation](https://www.lhncbc.nlm.nih.gov/RxNav/assets/publications/MED-RT_Documentation.pdf); [release notes](https://evs.nci.nih.gov/ftp1/MED-RT/Archive/MEDRT_Release_Notes_2025.05.05.txt)) | Probably, as a federal work, but I found no licence statement | **Phase 2**, after confirming terms. It is the only open source here for "what is this drug used for" |
| ATC | WHO Collaborating Centre, Oslo | Five-level anatomical/therapeutic/chemical hierarchy | **No.** "Copying and distribution for commercial purposes is not allowed" and "Changing or manipulating the material is not allowed" ([WHOCC copyright](https://atcddd.fhi.no/copyright_disclaimer/)). CC BY 4.0 permits both. RxNorm lists ATC at restriction level 0 ([techdoc §3.1](https://www.nlm.nih.gov/research/umls/rxnorm/docs/techdoc.html)), but that does not change WHO's own terms | **Exclude** from public layers |
| USP Medicare Model Guidelines v9.0 | USP | Category and class lists used for Part D formulary review ([USP MMG](https://usp.org/node/10811)) | Unclear: the page states no licence | **Exclude** until USP confirms terms |
| SNOMED CT classes via RxClass | SNOMED International | Disposition and structure classes | No: subject to the SNOMED CT affiliate licence ([RxNav terms](https://lhncbc.nlm.nih.gov/RxNav/TermsofService.html)) | **Exclude** |

FDA classes answer "what kind of drug is this" well. They do not answer "what condition does it treat"; only MED-RT does that among open sources, which is why it is the first phase 2 addition.

## 4. CMS sources

| Source | Grain and join key | Cadence | Notes | Phase |
|---|---|---|---|---|
| **NADAC** (National Average Drug Acquisition Cost) | Price per unit per NDC, with effective dates | Weekly files; monthly rates released the first Monday on or after the 15th ([Medicaid.gov, pharmacy pricing](https://www.medicaid.gov/medicaid/prescription-drugs/pharmacy-pricing)) | Since December 2024, generic monthly rates use a three-month moving average. Annual datasets are on data.gov ([NADAC 2026](https://catalog-beta.data.gov/dataset/nadac-national-average-drug-acquisition-cost-2026)) | 1 |
| **ASP payment limits and NDC–HCPCS crosswalk** | Payment limit per HCPCS billing unit; crosswalk from NDC to HCPCS | Quarterly (January, April, July, October), plus a seasonal vaccine release ([CMS, ASP pricing files](https://www.cms.gov/medicare/payment/part-b-drugs/asp-pricing-files)) | Some files are revised after release, so a quarter can change after we load it. Includes vaccine rows that use CPT codes (see below) | 1 |
| **Medicaid Drug Rebate Program product file** | One row per NDC: labeler, drug category and type, COD status, FDA approval and market dates, unit type, units per package, termination date, application number ([Medicaid.gov, MDRP data](https://www.medicaid.gov/medicaid/prescription-drugs/medicaid-drug-rebate-program/medicaid-drug-rebate-program-data)) | Quarterly, with weekly files of newly reported drugs | COD status replaced the DESI rating. A good second opinion on market and termination dates | 1 |
| **State Drug Utilization Data** | State × year × quarter × NDC × utilization type: units, prescriptions, amounts reimbursed ([field descriptions](https://www.cms.gov/files/document/medicaid-state-drug-utilization-data-field-descriptions.pdf)) | Quarterly | Counts under 11 are suppressed, with secondary suppression; a flag marks them. The best large fact table for dashboard tests. Past years are revised (see below) | 1 |
| **Part D formulary files** | Plan formulary × RxCUI, with an "11-digit proxy" NDC, tier, prior authorisation, step therapy, quantity limits ([PUF record layout 2027](https://data.cms.gov/sites/default/files/2026-10/PUFRecordLayout-2027.pdf)) | Monthly and quarterly releases | The NDC is a representative proxy for the RxCUI, so join on RxCUI, not NDC | 2 |
| **Part D Spending by Drug** | Brand name × generic name × manufacturer; no NDC or RxCUI ([data dictionary](https://data.cms.gov/sites/default/files/2025-05/Medicare%20Part%20D%20Spending%20by%20Drug%20Data%20Dictionary%2020250425_508.pdf)) | Annual and quarterly | Joins only by name matching, which is lossy | Defer |

**CPT codes must not be republished.** HCPCS Level I is the AMA's CPT. CMS's licence for CPT content limits use to internal use in CMS-administered programs and prohibits "transferring copies of CPT to any party not bound by this agreement," "creating any modified or derivative work of CPT" and "making any commercial use of CPT" ([CMS, CPT licence](https://www.cms.gov/license/ama)). CMS's older ASP downloads went through that licence page; the current page shows no licence gate ([ASP pricing files](https://www.cms.gov/medicare/payment/part-b-drugs/asp-pricing-files)), but the CPT codes inside are still the AMA's. **Proposal:** silver keeps only HCPCS Level II codes (a letter followed by four digits) and drops rows whose code is CPT, recording the count in the rejects report. Bronze keeps the files as delivered and stays private.

**Medicaid State Drug Utilization Data: terms and fit (added 2026-12-05).** The owner asked for it alongside NADAC. Data.gov's catalogue labels each annual SDUD dataset public domain, with access level "public" ([U.S. public domain label](https://www.usa.gov/publicdomain/label/1.0/), as cited by the data.gov entries). CMS suppresses counts under 11 itself and applies secondary suppression so suppressed cells can't be recovered from totals ([SDUD FAQ](https://www.medicaid.gov/medicaid/prescription-drugs/state-drug-utilization-data/state-drug-utilization-data-faq); [field descriptions](https://www.cms.gov/files/document/medicaid-state-drug-utilization-data-field-descriptions.pdf)); no other use or redistribution condition is stated. It fits phase 1 cleanly: it joins on the same package NDC as NADAC, its labeler, product and package segments build an `ndc11` without ambiguity, and it carries no personal data. Two cautions: CMS revises past years (an annual file can be replaced long after its year ends), so gold keeps the latest snapshot's row per NDC, state, quarter and utilisation type; and it is the largest source here, so one year should be sized before the archive is loaded.

**CMS terms otherwise.** The CMS pages above state no data licence beyond disclaimers that the files do not modify statute; I treat them as U.S. Government works ([17 U.S.C. § 105](https://www.law.cornell.edu/uscode/text/17/105)).

## 5. Join keys and the NDC format problem

**Three formats in use.**

- **FDA, today:** 10 digits in three hyphenated segments, labeler-product-package. The labeler segment is 4 or 5 digits, so the 10 digits come in three layouts: 4-4-2, 5-3-2 and 5-4-1. FDA's format page says only that the 10-digit NDC "can be in several different formats" ([FDA, NDC format](https://www.fda.gov/drugs/electronic-drug-registration-and-listing-system-edrls/national-drug-code-format)); the three layouts follow from its 4-or-5-digit labeler codes and are what the Directory's hyphenated codes show.
- **HIPAA billing:** 11 digits, 5-4-2, made by left-padding whichever segment is short. CMS files and RxNorm's normalised NDCs use it ([techdoc §6.0](https://www.nlm.nih.gov/research/umls/rxnorm/docs/techdoc.html)).
- **FDA, from 7 March 2033:** 12 digits, 6-4-2. Existing 10-digit NDCs are converted by adding leading zeros to segments "as needed"; FDA treats the result as the same NDC. A three-year labelling transition runs to 6 March 2036, and FDA expects HIPAA's 11-digit standard to be replaced on or before the effective date ([Federal Register, 5 March 2026](https://www.federalregister.gov/documents/2026/03/05/2026-04368/revising-the-national-drug-code-format-and-drug-label-barcode-requirements); [FDA, NDC format](https://www.fda.gov/drugs/electronic-drug-registration-and-listing-system-edrls/national-drug-code-format)).

**Rules for the pipeline.**

1. Derive `ndc11` only from a hyphenated NDC, by padding each segment to 5-4-2. An unhyphenated 10-digit string is ambiguous (`1234567890` could be 1234-5678-90 or 12345-678-90) and is rejected, not guessed.
2. Keep the delivered value (`ndc_as_delivered`), the layout (`ndc_layout`: `4-4-2`, `5-3-2`, `5-4-1`, `5-4-2`), `ndc11`, and `ndc12` (6-4-2, padded the same way) on every package row.
3. Cross-check our `ndc11` against NSDE's NCPDP-derived `NDC11`; disagreements go to rejects.
4. Treat NDCs as strings everywhere. Leading zeros are significant; spreadsheet-born CMS files sometimes lose them, which the rejects report should count.
5. **Product-level joins** use the 9-digit `ndc_product11` (labeler and product, padded to 5-4). RxNorm and FDA classes attach to products; NADAC, ASP crosswalk, MDRP and utilization attach to packages.
6. **Units differ by source.** NADAC prices a billing unit (each, mL, gram); ASP prices a HCPCS billing unit, which can be, say, 10 mg. Gold carries both and never subtracts one from the other without the crosswalk's conversion. This is the most likely place for a dashboard to mislead.

**Key map.**

```text
          labeler ──< product ──< package (ndc11) ──< NADAC price, SDUD utilisation
                        │  │            │
          substance >───┘  │            ├──< NDC–HCPCS crosswalk >── HCPCS Level II ──< ASP limit
                           │            └── MDRP product row (COD status, units, termination)
     FDA pharm class >─────┤
     RxNorm RxCUI  >───────┘ (via SPL Set ID or RxNorm NDC attribute) ──< Part D formulary
```

## 6. What BigQuery's public datasets already hold

- **RxNorm and HCPCS Level II.** Google announced both among healthcare public datasets in May 2017 ([announcement, as mirrored by AITopics](https://aitopics.org/doc/news:363BFF3B)), and Kaggle still lists an NLM RxNorm BigQuery dataset ([Kaggle](https://www.kaggle.com/datasets/nlm-nih/nlm-rxnorm)) and a CMS Medicare one ([Kaggle](https://www.kaggle.com/datasets/cms/cms-medicare)).
- **Unverified here:** the dataset IDs, table lists and last-updated dates. This environment has no Google credentials, Google's pages need JavaScript, and I found no FDA NDC, NADAC, ASP or MDRP table in any public listing I could read.

Run this once before building (free tier; region `US`):

```sql
SELECT schema_name, creation_time, last_modified_time
FROM `bigquery-public-data`.`region-us`.INFORMATION_SCHEMA.SCHEMATA
WHERE REGEXP_CONTAINS(LOWER(schema_name), r'fda|nlm|rxnorm|cms|medic|drug|ndc|hcpcs')
ORDER BY schema_name;
```

Then, for any hit, `SELECT table_name, ... FROM <dataset>.INFORMATION_SCHEMA.TABLES`. **Decision rule:** if a current, monthly-refreshed RxNorm exists there, gold references its RxCUIs and doesn't republish RxNorm tables beyond the NDC↔RxCUI bridge; if it is stale (no refresh since 2018-era), load the prescribable subset ourselves.

## 7. Licensing and attribution

- **FDA:** U.S. Government works ([17 U.S.C. § 105](https://www.law.cornell.edu/uscode/text/17/105)), and openFDA dedicates its copies to CC0 ([openFDA licence](https://open.fda.gov/license)). Data.gov's catalogue entries for the NDC Directory and for DailyMed show an ODbL licence URL ([NDC Directory](https://catalog.data.gov/dataset/national-drug-code-directory); [DailyMed](https://catalog.data.gov/dataset/dailymed)). That contradicts FDA's own CC0 statement for the same data and is, in my reading, a catalogue default, not a licence FDA asserts; ODbL's share-alike would otherwise bind our derived database. *Inference, not legal advice.*
- **NLM (RxNorm, DailyMed):** public domain for NLM-created content, with the attribution and currency obligations in section 2.
- **CMS:** U.S. Government works, except CPT (section 4).
- **Declared licence:** CC BY 4.0 on silver and gold, matching Experiment 001, covering our transformation, not the agencies' public domain facts. Credit line in each dataset description: *"Dave Holmes-Kinsella (github.com/dhk/computational-experiments), from U.S. Food and Drug Administration, National Library of Medicine and Centers for Medicare & Medicaid Services public data. This product uses publicly available data courtesy of the U.S. National Library of Medicine (NLM); NLM does not endorse it. Not endorsed by FDA or CMS. An NDC listing does not denote FDA approval or coverage."* Code is MIT.
- **No personal data.** Unlike the FCC files, none of these sources carries personal contact details as far as their published layouts show; labelers are companies and SDUD is suppressed below 11. Bronze stays private anyway, because it holds CPT rows and keeps every file as delivered.

## 8. Architecture

Same shape as Experiment 001: medallion for the pipeline, a star (with bridge tables for many-to-many links) in gold, DuckDB locally, Parquet batch loads, and a CLI whose Google Cloud commands default to a dry run.

```text
FDA, NLM, CMS files ──acquire──▶ raw/<source>/<snapshot-date>/ + manifest.json
                                    │
                         bronze/  one table per source file, every field as text,
                                  lineage: source, file SHA-256, line number, extra fields
                                    │   parse, type, NDC normalise, split multi-valued fields
                         silver/  typed tables per source, rejects, SCD2 histories
                                    │
                         gold/    star: dimensions, bridges, facts, ndc_wide view
                                    │
                         BigQuery: ndc_bronze (private), ndc_silver, ndc (public)
```

**Bronze.** One table per file: `fda_ndc_product`, `fda_ndc_package`, `fda_ndc_excluded_product`, `fda_ndc_excluded_package`, `fda_ndc_unfinished_*`, `fda_nsde`, `dailymed_rxnorm_mapping`, `dailymed_pharm_class_mapping`, `rxnorm_rxnconso`, `rxnorm_rxnrel`, `rxnorm_rxnsat` (prescribable subset only), `cms_nadac`, `cms_asp_payment_limit`, `cms_asp_ndc_hcpcs`, `cms_mdrp_product`. Partitioned by snapshot date. Nothing corrected or dropped.

**Silver.** Typed, one row per business key per snapshot, multi-valued FDA fields split into child tables (`product_substance`, `product_route`, `product_pharm_class`), `rejects` with reasons (ambiguous NDC, NSDE disagreement, CPT row, unparseable date), and these SCD2 histories, each with `valid_from`, `valid_to` (exclusive), `is_current`, an attribute hash and `history_source` (`observed` or `backfill_nsde` / `backfill_mdrp`):

| SCD2 history | Business key | Tracked attributes |
|---|---|---|
| `package_history` | `ndc11` | description, sample flag, marketing start and end, Directory status (listed, excluded E/U/I/D, absent), NSDE inactivation and reactivation dates |
| `product_history` | `ndc_product11` | proprietary and non-proprietary names, dosage form, routes, marketing category, application number, DEA schedule, labeler code |
| `labeler_history` | labeler code | labeler name (relabels and acquisitions show up here) |
| `product_class_history` | `ndc_product11` × class | FDA EPC/MoA/PE/CS membership |
| `ndc_rxcui_history` | `ndc11` × RxCUI | mapping validity (RxNorm remaps NDCs between releases) |
| `ndc_hcpcs_history` | `ndc11` × HCPCS | billing units, package size, effective quarter |
| `mdrp_history` | `ndc11` | COD status, drug type, termination date, unit type |

As in Experiment 001, `valid_from` is the date we observed a change; the source's own business dates travel as attributes.

**Gold (star).**

- **Dimensions:** `dim_package` (SCD2), `dim_product` (SCD2), `dim_labeler` (SCD2), `dim_substance` (SCD1, keyed on UNII), `dim_pharm_class` (SCD1, versioned), `dim_rxnorm_concept` (SCD1, carrying the release date), `dim_hcpcs` (Level II only, SCD1 per quarter), `dim_date`, `dim_state` (phase 2).
- **Bridges:** `bridge_product_substance` (with strength), `bridge_product_pharm_class`, `bridge_ndc_rxcui`, `bridge_ndc_hcpcs` (with billing-unit conversion). Each is SCD2-aware through `valid_from`/`valid_to`.
- **Facts:** `fact_package_snapshot` (one row per `ndc11` per weekly snapshot, with status, the as-of keys and NADAC at that date), `fact_package_change` (new, discontinued, excluded, reactivated, relabelled, reclassified, remapped), `fact_nadac_price` (per `ndc11` per effective date), `fact_asp_payment_limit` (per HCPCS per quarter), and in phase 2 `fact_medicaid_utilisation` (state × quarter × `ndc11` × utilisation type, with the suppression flag) and `fact_partd_formulary` (formulary × RxCUI × contract year).
- **Convenience view:** `ndc_wide`, one current row per package with product, labeler, substances, classes, RxCUI and current NADAC flattened, for dashboard tools that don't do joins well.

**Snapshot cadence.** Weekly, matching Experiment 001 and enough for every CMS source; FDA's daily updates would add rows without adding a source we can't already see weekly through NSDE dates.

**History backfill.** The FDA Directory offers only the current state. NSDE's marketing end and inactivation dates, and MDRP's termination and reactivation dates, can seed package status history, labelled as backfill. NADAC, ASP and SDUD publish their own past periods, so their facts can be loaded back to whatever each archive holds (NADAC annual datasets on data.gov go back to at least 2019; how far each archive reaches is to be measured, not assumed).

**Cost.** Unmeasured: this environment's proxy blocks fda.gov, accessdata.fda.gov, open.fda.gov and dailymed.nlm.nih.gov downloads, so file sizes will be recorded by the first `acquire` run. The phase 1 sources are reference files and price lists, not utilisation, so the expectation is a footprint smaller than Experiment 001's FCC bronze; SDUD in phase 2 is the one large table and should be sized before it is loaded.

## 9. Dashboard test cases

Each exercises a different thing a dashboard tool has to get right. Together they make a test suite like Experiment 001's tower-map spec.

1. **Drill-down from a package.** Search an NDC (any of the three formats), then walk package → product → substances → classes → RxCUI → HCPCS. Tests search on normalised keys, many-to-many bridges and hierarchy navigation.
2. **Price over time by class.** Weekly NADAC per unit for every package in an FDA EPC, brand against generic, with step changes annotated. Tests time series on SCD2 as-of joins and the three-month moving-average break in December 2024.
3. **Part B versus pharmacy price.** ASP payment limit per HCPCS unit against NADAC per NDC unit for crosswalked NDCs, after unit conversion. Tests whether a tool can carry a unit conversion through a bridge, and shows how easily it misleads without one.
4. **Market churn.** New NDCs, discontinuations, exclusions and relabels per month, by labeler and marketing category, from `fact_package_change`. Tests event facts and slowly changing labeler names.
5. **Medicaid utilisation map** (phase 2). Units and spend by state and quarter for a class, with suppressed cells shown as suppressed, not zero. Tests geography, large facts and honest handling of missing data.
6. **Data quality.** NDCs that CMS files reference but the FDA Directory and NSDE don't know; RxCUIs with no current NDC; CPT rows withheld per quarter. Tests whether the dashboard can show a rejects table as a first-class view.

## 10. Proposed layout

```text
experiments/002-ndc-drug-crosswalk/
  README.md
  LICENSE                       # MIT, code only
  pyproject.toml, uv.lock       # when the build starts
  src/ndcx/                     # acquire, bronze, silver, scd2, gold, bigquery, cli
  tests/                        # synthetic data, no network
  data/                         # manifests only; raw files gitignored
  bigquery/ddl/                 # generated, drift-tested
  docs/design/001-ndc-public-dataset.md
```

Shared code with Experiment 001 (SCD2 merge, manifest, dry-run BigQuery commands) should be copied first and extracted into `framework/` only once both pipelines use it unchanged, as the repository README recommends.

## Decisions for the owner

**Approved 2026-12-05:** the owner said yes to all six picks below.

1. **Source exclusions.** Exclude ATC, USP MMG and SNOMED-based classes from the public layers, use RxNorm's prescribable subset only, and drop CPT rows in silver. (My pick: yes to all.)
2. **Licence.** CC BY 4.0 on silver and gold, matching Experiment 001, with the NLM statement and FDA caveats in each description. (My pick: CC BY 4.0, for consistency across the two datasets.)
3. **Project and billing.** Same project `computational-experiments`, three new datasets `ndc_bronze`, `ndc_silver`, `ndc`. Billing is already on there. (My pick: same project.)
4. **Public access.** Silver and gold public by IAM grant after the first real load checks out; bronze private. (My pick: as for Experiment 001.)
5. **Phase 1 scope.** FDA NDC Directory, NSDE, RxNorm prescribable, FDA classes, NADAC, ASP and crosswalk, MDRP product file. Phase 2: SDUD, Part D formulary, MED-RT, full SPL. (My pick: as listed. SDUD later moved to phase 1 at the owner's request.)
6. **Research Ledger.** The repository links each experiment to a ledger question. This one is a dataset and dashboard testbed more than a research question; open a ledger entry anyway, or record it as infrastructure. (My pick: a short ledger entry, so the repository's convention holds.)

## As built (2026-12-05)

The pipeline in `src/ndcx/` follows this note, with these differences:

- **No DailyMed mapping files in phase 1.** Classes come from the Directory's `PHARM_CLASSES` and RxCUIs from RxNorm's `RXNSAT` NDC attributes, which already carry what the mapping files would add.
- **`dim_substance` is keyed on the substance name,** because the Directory's product file carries UNII preferred names, not UNII codes. Adding UNII codes needs the SPL or UNII files (phase 2).
- **NSDE and MDRP history backfill is deferred.** Histories start from the first observed snapshot; NSDE and MDRP dates travel as attributes.
- **RxNorm's ingredient hierarchy is not yet in gold.** `RXNREL` relationships are kept in silver (`rxnorm_relationship`).
- **`ndc_wide` is a table,** rebuilt with gold, so dashboard tools that can't query views still see it.
- **More dimensions are SCD Type 2 than the note listed.** RxNorm concepts (`dim_rxnorm_concept`), HCPCS codes (`dim_hcpcs`) and Medicaid rebate status (`dim_medicaid_rebate`) are SCD2 too, so every dimension whose attributes can change keeps its history. `dim_substance` and `dim_pharm_class` hold only their own key, so membership changes live in the SCD2 bridges. Facts (prices, payment limits, utilisation, snapshots, change events) are dated by their own period and are not SCD2.
- **Downloads.** `acquire` fetches the FDA and NLM files directly and, with `--medicaid`, NADAC, SDUD and the MDRP product file through data.medicaid.gov's catalogue. ASP and NSDE are side-loaded by hand and registered.
- **Licence-free RxNorm only, enforced.** `register` and `build` refuse the full RxNorm release and UMLS files; silver keeps only `SAB = 'RXNORM'` rows.
- **CMS files are read as CSV only.** Excel downloads are saved as CSV by hand and given a canonical name (`data/README.md`).
- **The relabel event was dropped** from `fact_package_change`: the labeler code is part of the NDC, so a relabelled package is a new NDC. Labeler name changes appear as `labeler_renamed`.
- **Column lists are unverified.** They follow each source's published definitions; the bronze layer keeps any unexpected column in `_extra_fields` and the build report lists missing and unexpected columns per file, so the first real build will show where a list is wrong.

## What this note did not verify

- File sizes, row counts and exact delimiters of every source (downloads blocked here).
- Whether NSDE keeps inactivated and discontinued NDCs in practice.
- The IDs, tables and freshness of Google's existing RxNorm, HCPCS and Medicare public datasets.
- MED-RT's licence terms.
- Which CPT codes appear in each quarter's ASP files, and whether any other CMS file here carries CPT.
- How far back each CMS archive (NADAC, ASP, SDUD, MDRP) reaches.
