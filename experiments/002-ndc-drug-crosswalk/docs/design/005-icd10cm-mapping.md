# 005: MED-RT conditions to ICD-10-CM codes

Status: built on made-up data; trial run on lobster pending. Not loaded to BigQuery or
Hugging Face. Full design, with the source checks behind it:
https://claude.ai/artifact/M1fC83n1mxzRyQaXLwWaS8

## Why

MED-RT names each condition by a MeSH ID. Claims, EHR extracts and most US analyses use
ICD-10-CM. The 2026-12-14 release left ICD-10 out because the usual crosswalk (UMLS) needs a
licence. Two open disease ontologies carry both MeSH and ICD-10-CM cross-references, so the
link can be made from public files only. DHK decided on 2026-12-16 to build both, keep every
ontology's rows with its source and match type, and publish the ICD-10-CM codes and titles.

## Sources and terms

- CDC NCHS ICD-10-CM, one release per fiscal year: the order file (codes, billable flag, short
  and long titles) and the tabular XML (chapters and blocks). US government work; credit NCHS
  and note that ICD-10-CM is based on WHO's ICD-10. Placed by hand (`data/README.md`).
- Human Disease Ontology (DOID), OBO, CC0. Downloaded by `acquire`.
- Mondo Disease Ontology, OBO, CC BY 4.0, credit the Monarch Initiative. Downloaded by `acquire`.
  Mondo marks each ICD-10-CM and MeSH xref with a `source="MONDO:..."` qualifier; only
  `MONDO:equivalentTo` is an equivalence, and `is_equivalent` keeps that.

Wikidata (CC0) also has both IDs but is patchy; it is not used. DrugCentral is CC BY-SA and is
not used.

## Tables

| Layer | Table | Grain |
|---|---|---|
| bronze | `doid_term`, `mondo_term` | one row per OBO tag line in a `[Term]` stanza, qualifiers and comment split off |
| bronze | `icd10cm_order` | one row per order-file line (fixed width) |
| bronze | `icd10cm_tabular` | one row per category under a tabular section |
| silver | `disease_xref` | ontology term to MeSH or ICD-10-CM code, codes dotted, ranges kept |
| silver | `disease_isa` | ontology `is_a` edges |
| silver | `icd10cm_code` | chapters, blocks, categories, subcategories and codes, with parent and fiscal year |
| silver | `condition_icd10cm` (+ history) | MED-RT condition, ontology, term, code, match type |
| gold | `dim_icd10cm` | one row per code, latest titles, first and last fiscal year |
| gold | `bridge_condition_icd10cm` | SCD Type 2 over `condition_icd10cm`; `condition_id` is `dim_condition.mesh_id` |

## How it maps

1. A MED-RT condition's MeSH concept, its descriptor and its supplementary record ID are looked
   up in each ontology's MeSH xrefs. Obsolete terms, and MeSH or ICD-10-CM xrefs Mondo marks
   obsolete (`MONDO:obsoleteEquivalent`), are skipped.
2. The term's own ICD-10-CM xrefs give rows with `match_type` exact, broader, narrower or range.
   A range is kept only when it is a block or chapter in `icd10cm_code`.
3. A term with no ICD-10-CM xref of its own borrows the codes of its nearest `is_a` ancestor that
   has some (up to 12 steps): `match_type` ancestor, with `path_length` and `via_term_id`.
4. When both ontologies give their own codes, each row's `agreement` says agree (same code),
   nested (one inside the other), disagree, or single_source. Both rows are kept on a disagreement.
5. Codes that are not in the ICD-10-CM release read are rejected (`icd10cm_code_unknown`) and
   counted, not mapped.

Each run maps from the latest ontology, ICD-10-CM and MED-RT/MeSH partitions up to the snapshot,
so a new release of any one of them refreshes the bridge and its history.

## Guard

The build report's `silver.icd10cm_map` counts coverage. Before gold, the build compares it with
the last build (same snapshot, else the newest earlier one) and stops with `CoverageDropError`
when conditions with their own codes, or either ontology's terms with an ICD-10-CM xref, fall by
more than 10%, or when the mapping was built with no rows. The ontology figures come from the
latest `disease_xref` partition, so a snapshot without a new DOID or Mondo file still has them. A person who expects the drop builds
again with `--allow-coverage-drop '<reason>'` (or `NDCX_ALLOW_COVERAGE_DROP`); the report keeps
the reason, and the weekly refresh then stops for a look instead of publishing.

## Not yet

- `sources.EXPECTED_FROM` does not list doid, mondo or icd10cm. Add them once the shared folder
  holds the files, so a later build can't publish the bridge empty.
- The next Hugging Face release needs the ICD-10-CM files in the shared folder first: an empty
  gold table is left out of the upload and the staging check stops on it.
- Disagreements between DOID and Mondo are kept and counted, not resolved.
