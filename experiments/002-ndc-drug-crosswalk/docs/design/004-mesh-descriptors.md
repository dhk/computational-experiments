# 004: MeSH descriptor IDs for MED-RT conditions

Status: built on made-up data; not yet run on real files or loaded to BigQuery.

## Why

VA MED-RT names each condition by a MeSH **concept** ID (M followed by 7 or 9 digits, for example
M0027589). A MeSH **descriptor** (D...) is the main heading; it holds one or more concepts, its
preferred meaning and narrower variants, so several M IDs can roll up to one D
([NLM, MeSH concept structure](https://www.nlm.nih.gov/mesh/concept_structure.html)). PubMed
indexing, ClinicalTrials.gov conditions and Wikidata's MeSH property use descriptors, so a
public condition table keyed only on M leaves every reader to do the mapping. DHK chose on
2026-12-15 to add the descriptor and keep the concept beside it.

## Source and terms

NLM's MeSH XML, from the current production year folder
(https://nlmpubs.nlm.nih.gov/projects/mesh/MESH_FILES/xmlmesh/):

- `desc<year>.zip`: descriptor records. NLM: "MeSH XML Descriptor and Qualifier files are
  updated annually."
- `supp<year>.zip`: supplementary concept records (SCRs, C...), which hold many rare diseases.
  NLM: "MeSH XML Supplemental Concept Records (SCR) are updated daily (Monday - Friday)."
  (https://www.nlm.nih.gov/databases/download/mesh.html)

Terms (https://www.nlm.nih.gov/databases/download/terms_and_conditions_mesh.html): "NLM freely
provides MeSH data." No charge or licence. Users agree to "acknowledge NLM as the source of the
data in a clear and conspicuous manner" and not to imply NLM endorsement, and those who
redistribute agree to keep it current or to "identify the version of MeSH being used". The
dataset already carries NLM's acknowledgement and no-endorsement statement (`NLM_STATEMENT` in
`bigquery.py`); every MeSH row carries `mesh_year`. The MeSH translation files (MTMS), which
these terms don't cover, are not used. This fits the CC BY 4.0 release with NLM credited.

## How it maps

- **Bronze** (`mesh.py`): MeSH records are large and nested, so an extractor keeps only what
  the mapping needs: a row per concept in each descriptor record, a row per concept in each
  SCR, and a row per heading each SCR is indexed under (`HeadingMappedTo`). Values are as
  delivered, including NLM's leading `*` on a major heading. The full files stay in `raw/`.
- **Silver** `mesh_concept_descriptor`: one row per concept and descriptor.
  - A descriptor's concepts map to that descriptor, preferred or not.
  - An SCR's concepts map to each descriptor the SCR is indexed under. A heading repeated
    with different qualifiers is kept once; `is_major_heading` is true when any copy is starred.
  - IDs are checked (M + 7 or 9 digits, D + 6 or 9 digits); a bad one goes to `rejects`.
  - The two files arrive on different schedules, so a snapshot with either one uses the
    latest partition of the other. SCD Type 2 history on (mesh_id, descriptor_id).
- **Gold**:
  - `bridge_condition_descriptor`: every descriptor each MED-RT condition rolls up to, in the
    current MeSH. A D or C ID given by MED-RT instead of an M is matched on the record.
  - `is_primary` marks one descriptor when the answer is unambiguous: the only one, or the
    only major heading. Otherwise none is primary, rather than picking one arbitrarily.
  - `dim_condition` gains `mesh_descriptor_id`, `mesh_descriptor_name`, `mesh_record_type` and
    `mesh_descriptor_count`. `bridge_ingredient_condition` gains `mesh_descriptor_id`.
  - The descriptor is the current one on every version of a link, not the one in force when
    the link was seen: MeSH moves concepts rarely, and readers join on today's headings.

## Left out

Tree numbers, scope notes, entry terms, qualifiers and pharmacological actions stay in the raw
files. Tree numbers would group conditions by MeSH category and are the obvious next addition.

## To check on real data

- How many MED-RT concepts are found in the descriptor file, in SCRs, and nowhere.
- How many conditions have no primary descriptor.
- Run time and memory of the SCR parse; the supplementary file is the larger of the two.
- Whether MED-RT's MeSH year matches the production year downloaded.
