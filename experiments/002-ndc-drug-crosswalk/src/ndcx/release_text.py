"""The words a release publishes beyond column descriptions: one place, three readers.

The Hugging Face card (people), the agent files (``llms.txt``, ``agents/CONTEXT.md``,
``agents/semantics.json``) and, where they overlap, BigQuery read from here, so a fact is
changed once (Doc Watson standard 0.3.0, principle 6).

What lives elsewhere, on purpose:

* column descriptions: ``columns.py`` (BigQuery's column descriptions use the same text);
* one-line table summaries, credit, NLM's statement and the caveats: ``bigquery.py``
  (``DESCRIPTIONS``, ``CREDIT``, ``NLM_STATEMENT``, ``CAVEATS``), shown in BigQuery's
  dataset and table descriptions.

What lives here: the title, the grain, keys and joins of each gold table, the rules an
agent must follow, the longer card sections, and the worked questions. Every
``primary_key`` is checked on the staged files (``huggingface.key_problems``) and every
worked question runs on them (``agent_docs.run_questions``), so neither is published
unless it held on that release.
"""

from __future__ import annotations

TITLE = "NDC drug crosswalk: FDA, RxNorm and CMS drug data by NDC"
SUMMARY = (
    "Every U.S. drug package and product known to FDA's NDC Directory and NSDE, joined by National Drug "
    "Code to RxNorm concepts (NLM), Medicaid acquisition costs (NADAC), Medicare Part B payment limits and "
    "HCPCS codes (ASP), Medicaid rebate status and Medicaid State Drug Utilization Data (CMS), and the "
    "conditions VA MED-RT says each ingredient may treat or prevent, keyed to MeSH descriptors (NLM) and to "
    "ICD-10-CM codes (CDC NCHS) through the DOID and Mondo disease ontologies. A star schema "
    "with Type 2 history, rebuilt from the government files each week; ndc_wide gives one flat current row "
    "per package."
)
PIPELINE_URL = "https://github.com/dhk/computational-experiments/tree/main/experiments/002-ndc-drug-crosswalk"
# What changed in each published snapshot, for people who use the data.
CHANGELOG_URL = PIPELINE_URL.replace("/tree/", "/blob/") + "/CHANGELOG.md"
# What changed in the drug data, week by week (drugs.dhk.io, built from each snapshot's change report):
# a page per week with a written summary and tables, its Markdown twin, the full JSON, every change as
# CSV, and one CSV of every week's counts for time series. The changelog above is about the dataset.
WEEKLY_CHANGES_URL = "https://drugs.dhk.io/changes/"
WEEKLY_CHANGES = {
    "index": WEEKLY_CHANGES_URL,
    "index_markdown": "https://drugs.dhk.io/changes.md",
    "index_json": "https://drugs.dhk.io/changes.json",
    "counts_csv": "https://drugs.dhk.io/changes/counts.csv",
    "week": "https://drugs.dhk.io/changes/<snapshot_date>/",
    "week_markdown": "https://drugs.dhk.io/changes/<snapshot_date>.md",
    "week_json": "https://drugs.dhk.io/changes/<snapshot_date>.json",
    "week_csv": "https://drugs.dhk.io/changes/<snapshot_date>.csv",
    "methods": "https://drugs.dhk.io/changes/methods.md",
    "feed": "https://drugs.dhk.io/changes/feed.xml",
}

# Rules an agent must read before writing a query. Plain text; the card shows them too.
RULES = (
    "Key packages on ndc11: 11 digits, 5-4-2, no hyphens. ndc11_hyphenated is for display. A 10-digit NDC "
    "is ambiguous (4-4-2, 5-3-2 or 5-4-1 with a leading zero added in different places); convert it from its "
    "hyphenated form, never by guessing. Products key on ndc_product11 (the first 9 digits of ndc11).",
    "Tables with valid_from, valid_to and is_current are SCD Type 2. For the current state filter is_current. "
    "For the state on a date d use valid_from <= d and d < coalesce(valid_to, date '9999-12-31'). These are "
    "the dates the pipeline observed a change in a weekly snapshot, not marketing or effective dates.",
    "fact_package_snapshot has one row per package per weekly snapshot. Filter one snapshot_date before "
    "counting packages, or every package is counted once per snapshot.",
    "In fact_medicaid_utilisation, exclude is_national_total rows (state XX) when adding up states. Rows with "
    "suppressed = true have null counts because CMS suppresses counts under 11: sums are lower bounds, and "
    "a null is never a zero. Add both utilization_type values (FFSU and MCOU) for a state's total.",
    "NADAC is per pricing_unit (EA, ML or GM), not per package, and is an average pharmacy acquisition cost, "
    "not what a payer or patient pays.",
    "ASP payment_limit is per HCPCS billing unit, not per NDC unit; bridge_ndc_hcpcs.bill_units_per_pkg "
    "converts a package into billing units.",
    "Only HCPCS Level II codes appear. CPT codes are withheld under the AMA licence, so the absence of a CPT "
    "code says nothing about how a drug is billed.",
    "An NDC listing does not mean FDA approval, and presence in a CMS file does not mean Medicare or Medicaid "
    "coverage. Nothing here is for clinical or dosing decisions.",
    "bridge_ingredient_condition holds VA MED-RT reference links: say an ingredient 'may treat' or 'may "
    "prevent' a condition (VA MED-RT), never that a drug is approved or indicated for it. Contraindications "
    "are not published. To reach a package, join bridge_ndc_ingredient on ingredient_rxcui = rxcui. To join "
    "conditions to PubMed, ClinicalTrials.gov or Wikidata, use mesh_descriptor_id (D...), not mesh_id (a MeSH "
    "concept, M...); it is null where a condition rolls up to several descriptors, which bridge_condition_descriptor lists.",
    "bridge_condition_icd10cm links a MED-RT condition to ICD-10-CM through DOID's and Mondo's cross-references; "
    "neither MED-RT nor CMS makes these links, and they are not billing guidance. Keep match_type in view: exact "
    "is the ontology's own link, ancestor borrows a broader term's code. Both ontologies' rows are kept; agreement "
    "says whether they match. Join condition_id to dim_condition.mesh_id and icd10cm_code to dim_icd10cm.",
    "Pin the release tag when reading the files, so a result can be reproduced.",
)

# Gold tables: grain, primary key (checked unique and non-null on the staged files), joins, notes.
# Order is the card's order: the flat table first, then dimensions, bridges and facts.
TABLES: dict[str, dict] = {
    "ndc_wide": {
        "grain": "One row per package NDC (ndc11), current state only.",
        "primary_key": ("ndc11",),
        "joins": ("Any table on ndc11 or ndc_product11; labeler_code to dim_labeler.",),
        "notes": ("Lists (substances, classes, RxCUIs, HCPCS codes) are '; '-separated strings. Use the bridges "
                  "for one row per item.",
                  "The NADAC columns hold the latest rate in the files, whatever its date."),
    },
    "dim_package": {
        "grain": "One row per package NDC per version (SCD Type 2).",
        "primary_key": ("package_sk",),
        "joins": ("fact_package_snapshot.package_sk; ndc_product11 to dim_product.",),
        "notes": ("directory_status is listed, excluded_ plus FDA's flag, or absent (known only from NSDE).",
                  "ndc_as_delivered, ndc_layout and ndc12 record how the source wrote the code."),
    },
    "dim_product": {
        "grain": "One row per product NDC (ndc_product11) per version.",
        "primary_key": ("product_sk",),
        "joins": ("fact_package_snapshot.product_sk; labeler_code to dim_labeler; ndc_product11 to the "
                  "product bridges.",),
        "notes": (),
    },
    "dim_labeler": {
        "grain": "One row per labeler code per version; a rename opens a new version.",
        "primary_key": ("labeler_sk",),
        "joins": ("fact_package_snapshot.labeler_sk; labeler_code to dim_product.",),
        "notes": ("Labeler names are published as FDA lists them, including labelers named after a person.",),
    },
    "dim_substance": {
        "grain": "One row per active substance name.",
        "primary_key": ("substance_sk",),
        "joins": ("bridge_product_substance.substance_sk.",),
        "notes": (),
    },
    "dim_pharm_class": {
        "grain": "One row per FDA pharmacologic class and class type.",
        "primary_key": ("pharm_class_sk",),
        "joins": ("bridge_product_pharm_class.pharm_class_sk.",),
        "notes": (),
    },
    "dim_rxnorm_concept": {
        "grain": "One row per RxNorm concept (rxcui) per version.",
        "primary_key": ("rxnorm_concept_sk",),
        "joins": ("rxcui to bridge_ndc_rxcui (filter is_current on both, or join as of a date).",),
        "notes": ("Current Prescribable Content only, with RxNorm's own names (SAB RXNORM).",),
    },
    "dim_hcpcs": {
        "grain": "One row per HCPCS Level II code per version.",
        "primary_key": ("hcpcs_sk",),
        "joins": ("hcpcs_code to bridge_ndc_hcpcs and fact_asp_payment_limit.",),
        "notes": (),
    },
    "dim_medicaid_rebate": {
        "grain": "One row per package NDC per version of its Medicaid Drug Rebate Program record.",
        "primary_key": ("mdrp_sk",),
        "joins": ("ndc11 to dim_package or ndc_wide.",),
        "notes": ("Only packages in the rebate program's product file appear.",),
    },
    "bridge_product_substance": {
        "grain": "One row per product, active substance and version, with strength.",
        "primary_key": ("ndc_product11", "substance_sk", "valid_from"),
        "joins": ("ndc_product11 to dim_product; substance_sk to dim_substance.",),
        "notes": ("strength is text as FDA delivers it; ordinal keeps FDA's order.",),
    },
    "bridge_product_pharm_class": {
        "grain": "One row per product, pharmacologic class and version.",
        "primary_key": ("ndc_product11", "class_name", "valid_from"),
        "joins": ("ndc_product11 to dim_product; pharm_class_sk to dim_pharm_class.",),
        "notes": ("class_type EPC is the established pharmacologic class most readers want.",),
    },
    "bridge_ndc_rxcui": {
        "grain": "One row per package, RxNorm concept and version.",
        "primary_key": ("ndc11", "rxcui", "valid_from"),
        "joins": ("ndc11 to dim_package or ndc_wide; rxcui to dim_rxnorm_concept.",),
        "notes": ("A package can map to several concepts, and many packages have none.",),
    },
    "bridge_ndc_hcpcs": {
        "grain": "One row per package, HCPCS Level II code and version, with billing units.",
        "primary_key": ("ndc11", "hcpcs_code", "valid_from"),
        "joins": ("ndc11 to dim_package or ndc_wide; hcpcs_code to dim_hcpcs and fact_asp_payment_limit.",),
        "notes": ("Only Part B drugs in CMS's ASP crosswalk appear.",),
    },
    "dim_condition": {
        "grain": "One row per MeSH condition that MED-RT links to an ingredient.",
        "primary_key": ("mesh_id",),
        "joins": ("mesh_id to bridge_ingredient_condition and bridge_condition_descriptor; mesh_descriptor_id to "
                  "MeSH descriptors elsewhere (PubMed, ClinicalTrials.gov, Wikidata).",),
        "notes": ("condition_name is MED-RT's latest name for the MeSH ID; has_current_link is false once every "
                  "link to it has closed.",
                  "mesh_id is a MeSH concept (M...); mesh_descriptor_id is the descriptor (D...) it rolls up to in "
                  "the current MeSH, null when there are several and none is the only major heading, or MeSH "
                  "lacks the concept."),
    },
    "bridge_condition_descriptor": {
        "grain": "One row per MED-RT condition and MeSH descriptor it rolls up to, in the current MeSH.",
        "primary_key": ("mesh_id", "descriptor_id"),
        "joins": ("mesh_id to dim_condition and bridge_ingredient_condition.",),
        "notes": ("A concept in a descriptor record has one descriptor; one in a supplementary record (C...) has "
                  "a row per heading NLM indexes it under. is_primary marks the one dim_condition uses.",
                  "Current state only: the mapping is from the latest MeSH files the pipeline read (mesh_year)."),
    },
    "dim_icd10cm": {
        "grain": "One row per ICD-10-CM chapter, block, category, subcategory and code (CDC NCHS).",
        "primary_key": ("icd10cm_code",),
        "joins": ("icd10cm_code to bridge_condition_icd10cm; parent_code to icd10cm_code for the next level up.",),
        "notes": ("Codes are dotted as NCHS prints them (E11.9); blocks and chapters are code ranges (E08-E13).",
                  "is_billable is NCHS's flag for the fiscal year; first_fiscal_year and last_fiscal_year span the "
                  "releases the pipeline read, not the code's whole life.",
                  "ICD-10-CM is NCHS's U.S. clinical modification of the World Health Organization's ICD-10."),
    },
    "bridge_condition_icd10cm": {
        "grain": "One row per MED-RT condition, ontology term, ICD-10-CM code, match type and version.",
        "primary_key": ("condition_id", "source", "source_term_id", "icd10cm_code", "match_type", "valid_from"),
        "joins": ("condition_id to dim_condition.mesh_id; icd10cm_code to dim_icd10cm.",),
        "notes": ("source is doid (Human Disease Ontology, CC0) or mondo (Mondo, CC BY 4.0). Where the two give "
                  "different codes both rows are kept; agreement says agree, nested, disagree or single_source (null on ancestor rows).",
                  "is_equivalent is true where Mondo marks the link an equivalence, false where it does not, and "
                  "null for DOID. ancestor rows have path_length above 0 and via_term_id the ancestor.",
                  "These links come from the ontologies, not from MED-RT, CMS or a coding authority."),
    },
    "bridge_ingredient_condition": {
        "grain": "One row per RxNorm ingredient, MED-RT relation, MeSH condition and version.",
        "primary_key": ("rxcui", "relation", "mesh_id", "valid_from"),
        "joins": ("rxcui to bridge_ndc_ingredient.ingredient_rxcui or dim_rxnorm_concept; mesh_id to "
                  "dim_condition.",),
        "notes": ("relation is may_treat or may_prevent. These are VA reference links, not FDA-approved "
                  "indications.",
                  "mesh_descriptor_id is the condition's descriptor in the current MeSH, the same on every version "
                  "of a link."),
    },
    "bridge_ndc_ingredient": {
        "grain": "One row per current package and RxNorm ingredient (IN, PIN or MIN).",
        "primary_key": ("ndc11", "ingredient_rxcui"),
        "joins": ("ndc11 to dim_package or ndc_wide; ingredient_rxcui to bridge_ingredient_condition.rxcui.",),
        "notes": ("Built from the current bridge_ndc_rxcui by walking RxNorm's ingredient relationships "
                  "downwards only; packages without an RxCUI have no rows.",),
    },
    "fact_package_snapshot": {
        "grain": "One row per package NDC per weekly snapshot.",
        "primary_key": ("snapshot_date", "ndc11"),
        "joins": ("package_sk, product_sk and labeler_sk to the version that held on snapshot_date.",),
        "notes": ("The NADAC columns hold the rate in effect on snapshot_date (latest effective_date on or "
                  "before it).",),
    },
    "fact_package_change": {
        "grain": "One row per change the pipeline observed between snapshots.",
        "primary_key": (),
        "joins": ("ndc11, ndc_product11 or labeler_code, depending on change_type.",),
        "notes": ("The first snapshot is the baseline and records no changes.",),
    },
    "fact_nadac_price": {
        "grain": "One row per package NDC per NADAC effective date.",
        "primary_key": ("ndc11", "effective_date"),
        "joins": ("ndc11 to dim_package or ndc_wide.",),
        "notes": ("When CMS restates a rate, the row from the latest weekly file (as_of_date) is kept.",),
    },
    "fact_asp_payment_limit": {
        "grain": "One row per HCPCS Level II code per quarter.",
        "primary_key": ("hcpcs_code", "effective_quarter"),
        "joins": ("hcpcs_code to dim_hcpcs and bridge_ndc_hcpcs.",),
        "notes": (),
    },
    "fact_medicaid_utilisation": {
        "grain": "One row per package NDC, state, quarter and utilisation type.",
        "primary_key": ("ndc11", "state", "year", "quarter", "utilization_type"),
        "joins": ("ndc11 to dim_package or ndc_wide.",),
        "notes": ("CMS revises past quarters; the row from the latest snapshot that carried it is kept "
                  "(source_snapshot_date).",),
    },
    "dim_snapshot": {
        "grain": "One row per snapshot the pipeline built, whether or not anything in it changed.",
        "primary_key": ("snapshot_date",),
        "joins": (("snapshot_date to fact_source_load, fact_medicaid_load and fact_package_snapshot "
                   "(through package_snapshot_date)."),),
        "notes": (("role is baseline for the first snapshot with FDA package files, week after it and pre_baseline "
                   "before it. The weekly change report has one week per week row."),
                  ("package_snapshot_date is the newest snapshot with FDA package files at or before this one: the "
                   "package state a week without FDA files reads.")),
    },
    "fact_source_load": {
        "grain": "One row per source file per snapshot, as the snapshot's manifest lists it.",
        "primary_key": ("snapshot_date", "file"),
        "joins": ("snapshot_date to dim_snapshot.",),
        "notes": ("sha256 identifies the file's content; a file fetched again unchanged has the same sha256.",),
    },
    "fact_medicaid_load": {
        "grain": "One row per Medicaid utilisation quarter per snapshot that delivered it.",
        "primary_key": ("snapshot_date", "year", "quarter"),
        "joins": ("snapshot_date to dim_snapshot; year and quarter to fact_medicaid_utilisation.",),
        "notes": (("load_type is initial for a quarter's first load, refresh when its content_hash differs from the "
                   "previous load and unchanged otherwise. fact_medicaid_utilisation keeps only the latest load's "
                   "rows."),),
    },
    "dim_date": {
        "grain": "One row per calendar day from the earliest to the latest date in the facts.",
        "primary_key": ("date_day",),
        "joins": ("Any date column.",),
        "notes": (),
    },
}

# Longer card sections, markdown. CREDIT, NLM_STATEMENT and CAVEATS come from bigquery.py.
SECTIONS = (
    ("sources", "Sources", (
        "- **FDA NDC Directory** and **NDC SPL Data Elements (NSDE):** packages, products, labelers, substances, "
        "pharmacologic classes, marketing dates.\n"
        "- **NLM RxNorm, Current Prescribable Content:** concepts and the NDC to RxCUI mapping.\n"
        "- **CMS NADAC:** weekly national average drug acquisition cost per unit.\n"
        "- **CMS ASP pricing files:** Medicare Part B payment limits and the NDC to HCPCS crosswalk.\n"
        "- **CMS Medicaid Drug Rebate Program product file** and **State Drug Utilization Data.**\n"
        "- **VA MED-RT:** may_treat and may_prevent links from RxNorm ingredients to MeSH conditions.\n"
        "- **NLM MeSH:** each condition's MeSH concept rolled up to its descriptor (main heading); the MeSH year is "
        "in mesh_year.\n"
        "- **CDC NCHS ICD-10-CM:** codes, titles and billable flags (order file) and blocks and chapters (tabular "
        "list) of the fiscal year's release; a U.S. modification of the WHO's ICD-10.\n"
        "- **Human Disease Ontology (DOID, CC0)** and **Mondo Disease Ontology (CC BY 4.0, Monarch Initiative):** "
        "the MeSH and ICD-10-CM cross-references that link MED-RT conditions to ICD-10-CM.")),
    ("withheld", "What is withheld", (
        "- **CPT codes** (AMA licence) never reach silver or gold. The stager refuses a file that holds a "
        "CPT-shaped code.\n"
        "- **Medicaid small cells** stay null as CMS suppresses them (counts under 11); they are never filled.\n"
        "- **Silver and bronze** are not on Hugging Face. Silver (typed tables, histories, rejects) is public "
        "in BigQuery; bronze, the files as delivered, is private.")),
    ("limits", "Limits", (
        "- Type 2 history starts with the first snapshot this pipeline built; earlier changes are not "
        "reconstructed.\n"
        "- NADAC covers retail community pharmacy drugs; ASP covers Part B drugs; SDUD covers Medicaid only. A "
        "package missing from one of them is out of that program's scope, not necessarily unpriced or unused.\n"
        "- RxNorm and HCPCS mappings are as the sources publish them; this pipeline adds none.\n"
        "- Package to ingredient rows are derived by walking RxNorm's own relationships; MED-RT conditions "
        "are reference links, not FDA-approved indications, and contraindications are not published.\n"
        "- Condition to ICD-10-CM links are as DOID and Mondo publish them; the pipeline adds only the ancestor "
        "rows, where a term has no code and its nearest coded is_a ancestor does. Many MED-RT conditions reach "
        "no ICD-10-CM code; the build report counts how many do.")),
)

# Worked questions: run on the staged files when staging, results published with the engine and release.
# SQL uses bare table names and only functions DuckDB and BigQuery share. {snapshot} is the pinned snapshot.
QUESTIONS = (
    {"id": "packages_by_status",
     "question": "How many packages does the pinned snapshot hold, by FDA Directory status?",
     "sql": """
select directory_status, count(*) as packages
from fact_package_snapshot
where snapshot_date = date '{snapshot}'
group by directory_status
order by packages desc, directory_status"""},
    {"id": "top_labelers",
     "question": "Which labelers have the most listed packages in the pinned snapshot? (Surrogate-key join to "
                 "the labeler version that held on that date.)",
     "sql": """
select l.labeler_code, l.labeler_name, count(*) as listed_packages
from fact_package_snapshot f
join dim_labeler l on l.labeler_sk = f.labeler_sk
where f.snapshot_date = date '{snapshot}' and f.directory_status = 'listed'
group by l.labeler_code, l.labeler_name
order by listed_packages desc, l.labeler_code
limit 10"""},
    {"id": "top_epc_classes",
     "question": "Which established pharmacologic classes (EPC) cover the most current products?",
     "sql": """
select class_name, count(distinct ndc_product11) as products
from bridge_product_pharm_class
where is_current and class_type = 'EPC'
group by class_name
order by products desc, class_name
limit 10"""},
    {"id": "nadac_coverage",
     "question": "How many packages have a NADAC rate, by pricing unit and rate-setting class, taking each "
                 "package's latest rate?",
     "sql": """
with latest as (
  select ndc11, max(effective_date) as effective_date
  from fact_nadac_price
  group by ndc11
)
select p.pricing_unit, p.classification_for_rate_setting, count(*) as packages
from fact_nadac_price p
join latest l on l.ndc11 = p.ndc11 and l.effective_date = p.effective_date
group by p.pricing_unit, p.classification_for_rate_setting
order by packages desc, p.pricing_unit, p.classification_for_rate_setting"""},
    {"id": "medicaid_by_state",
     "question": "Which states reimbursed the most Medicaid dollars in the latest quarter, and how many of "
                 "their rows are suppressed?",
     "sql": """
with q as (select max(quarter_start_date) as d from fact_medicaid_utilisation)
select u.state,
       sum(u.number_of_prescriptions) as prescriptions,
       sum(u.medicaid_amount_reimbursed) as medicaid_amount_reimbursed,
       sum(case when u.suppressed then 1 else 0 end) as suppressed_rows
from fact_medicaid_utilisation u
join q on u.quarter_start_date = q.d
where not u.is_national_total
group by u.state
order by medicaid_amount_reimbursed desc, u.state
limit 10"""},
    {"id": "part_b_codes",
     "question": "Which HCPCS codes map to the most current packages, with their latest Part B payment limit "
                 "per billing unit?",
     "sql": """
with latest as (
  select hcpcs_code, max(quarter_start_date) as d
  from fact_asp_payment_limit
  group by hcpcs_code
)
select b.hcpcs_code, count(distinct b.ndc11) as packages, a.effective_quarter, a.payment_limit
from bridge_ndc_hcpcs b
left join latest l on l.hcpcs_code = b.hcpcs_code
left join fact_asp_payment_limit a on a.hcpcs_code = l.hcpcs_code and a.quarter_start_date = l.d
where b.is_current
group by b.hcpcs_code, a.effective_quarter, a.payment_limit
order by packages desc, b.hcpcs_code
limit 10"""},
    {"id": "changes_this_week",
     "question": "What changed in the pinned snapshot compared with the one before?",
     "sql": """
select change_type, count(*) as changes
from fact_package_change
where change_date = date '{snapshot}'
group by change_type
order by changes desc, change_type"""},
)

CITATION = {"key": "holmeskinsella_ndc_drug_crosswalk", "author": "Holmes-Kinsella, Dave",
            "publisher": "Hugging Face"}
