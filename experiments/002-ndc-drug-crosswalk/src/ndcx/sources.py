"""The source files the pipeline reads, and the columns each is expected to carry.

Every source is a delimited text file, either placed directly in a snapshot
directory or inside a zip there. Bronze maps each delivered header to the
canonical column names below (lower case, non-alphanumerics as ``_``), so the
bronze tables keep a stable schema; any delivered column that maps to none of
them is kept, with its value, in ``_extra_fields``, and canonical columns the
file lacks are reported as missing. Nothing is dropped.

The column lists are transcribed from the agencies' documentation where it
could be read, and otherwise from published examples; none could be checked
against a downloaded file from the environment this was written in (its proxy
refused fda.gov, accessdata.fda.gov, dailymed and download.nlm.nih.gov). The
first real ``build`` report lists every unexpected and missing column, which
is how they get corrected.

* FDA NDC Directory: ``product.txt`` and ``package.txt`` in ``ndctext.zip``,
  tab-delimited with a header row; excluded products and packages in
  ``ndc_excluded.zip`` with the same columns
  (https://www.fda.gov/drugs/drug-approvals-and-databases/national-drug-code-directory).
* FDA NDC SPL Data Elements (NSDE), CSV with a header row
  (https://www.fda.gov/industry/structured-product-labeling-resources/nsde).
* RxNorm Current Prescribable Content: ``rrf/RXNCONSO.RRF``, ``RXNSAT.RRF`` and
  ``RXNREL.RRF``, pipe-delimited with a trailing pipe and no header; layouts
  from the RxNorm technical documentation, section 12
  (https://www.nlm.nih.gov/research/umls/rxnorm/docs/techdoc.html).
* CMS NADAC weekly file, CSV (data definitions:
  https://www.medicaid.gov/sites/default/files/2021-01/nadacdatadefinitions.pdf).
* CMS ASP payment limit file and NDC-HCPCS crosswalk, CSV, each with title
  lines above the header (https://www.cms.gov/medicare/payment/part-b-drugs/asp-pricing-files).
* CMS Medicaid Drug Rebate Program product file, CSV.
* CMS Medicaid State Drug Utilization Data, CSV, one file per year (field
  descriptions: https://www.cms.gov/files/document/medicaid-state-drug-utilization-data-field-descriptions.pdf).
* VA MED-RT, XML: ``Core_MEDRT_YYYY.MM.DD_XML.xml`` inside
  ``Core_MEDRT_XML.zip``, which NCI EVS overwrites with each monthly release
  (https://evs.nci.nih.gov/ftp1/MED-RT/; MED-RT Documentation, table 1). Bronze
  reads its ``<association>`` records, one row each, with these child elements
  as columns; nested children (qualifiers) go to ``_extra_fields``.
* NLM MeSH, XML: descriptor records (``desc<year>.xml`` in ``desc<year>.zip``)
  and supplementary concept records (``supp<year>.xml`` in ``supp<year>.zip``)
  (https://www.nlm.nih.gov/databases/download/mesh.html). MeSH records are
  large and deeply nested, so ``mesh.py`` reads only the fields the
  concept-to-descriptor mapping needs, one row per concept or per heading
  mapping; the files themselves stay in ``raw/``. Terms: free, crediting NLM
  and naming the MeSH year
  (https://www.nlm.nih.gov/databases/download/terms_and_conditions_mesh.html).
"""

from __future__ import annotations

import fnmatch
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path


def normalise(name: str) -> str:
    """Canonical column name: lower case, runs of non-alphanumerics as one ``_``."""
    n = re.sub(r"[^0-9a-z]+", "_", name.strip().lower().lstrip("﻿")).strip("_")
    return n or "unnamed"


@dataclass(frozen=True)
class Source:
    table: str                      # bronze table name
    family: str                     # file group used in manifests and reports
    pattern: str                    # glob (case-insensitive) in the snapshot directory
    columns: tuple[str, ...]        # canonical columns, in published order
    delimiter: str = ","
    member: str | None = None       # regex for the member inside the zip ``pattern``
    header: bool = True             # False: fixed positional ``columns`` (RRF)
    trailing_delimiter: bool = False
    anchors: tuple[str, ...] = ()   # canonical columns that identify the header row
    aliases: dict[str, str] = field(default_factory=dict)       # normalised name -> canonical
    alias_patterns: tuple[tuple[str, str], ...] = ()           # (regex, canonical)
    multi: bool = False             # several matching files append to one partition
    acquire_url: str | None = None  # stable download URL, if there is one
    xml_record: str | None = None   # XML source: the element that is one record (its children are columns)
    xml_rows: str | None = None     # XML source whose rows a named extractor (mesh.py, icd10cm.py) makes from each record
    line_rows: str | None = None    # line-oriented source read by a named extractor in ontology.py (OBO, fixed width)
    allow_empty: bool = False       # True: a file with a header and no rows still counts as loaded (none today)

    def canonical(self, delivered: str) -> str | None:
        n = normalise(delivered)
        if n in self.columns:
            return n
        if n in self.aliases:
            return self.aliases[n]
        for rx, target in self.alias_patterns:
            if re.fullmatch(rx, n):
                return target
        return None

    @property
    def quoted(self) -> bool:
        return self.delimiter == ","


def _cols(spec: str) -> tuple[str, ...]:
    return tuple(spec.split())


FDA_PRODUCT = _cols("""
productid productndc producttypename proprietaryname proprietarynamesuffix nonproprietaryname
dosageformname routename startmarketingdate endmarketingdate marketingcategoryname
applicationnumber labelername substancename active_numerator_strength active_ingred_unit
pharm_classes deaschedule ndc_exclude_flag listing_record_certified_through
""")
FDA_PACKAGE = _cols("""
productid productndc ndcpackagecode packagedescription startmarketingdate endmarketingdate
ndc_exclude_flag sample_package
""")
RXNCONSO = _cols("rxcui lat ts lui stt sui ispref rxaui saui scui sdui sab tty code str srl suppress cvf")
RXNSAT = _cols("rxcui lui sui rxaui stype code atui satui atn sab atv suppress cvf")
RXNREL = _cols("rxcui1 rxaui1 stype1 rel rxcui2 rxaui2 stype2 rela rui srui sab sl rg dir suppress cvf")

FDA_NDC_ZIP = "ndctext.zip"
FDA_EXCLUDED_ZIP = "ndc_excluded.zip"
RXNORM_ZIP = "RxNorm_full_prescribe_*.zip"
# The fixed name holds the current release; an archived one is Core_MEDRT_YYYY.MM.DD_XML.zip.
MEDRT_ZIP = "core_medrt*_xml.zip"
# NLM publishes MeSH per production year. Next year's files can be listed from November, but on
# 2026-12-15 the 2027 addresses redirected to an error page, and on 2026-12-29 the 2026 ones did too.
# Any year's file is read. ``acquire`` fetches this year; the weekly refresh tries next year first,
# then this one, and keeps the last good files when neither downloads (``weekly.mesh_targets``).
MESH_YEAR = 2026
MESH_DESC_ZIP = "desc[0-9][0-9][0-9][0-9].zip"
MESH_SUPP_ZIP = "supp[0-9][0-9][0-9][0-9].zip"
MESH_URL = "https://nlmpubs.nlm.nih.gov/projects/mesh/MESH_FILES/xmlmesh/"
# File family -> (file name prefix, raw pattern) for the yearly MeSH zips.
MESH_FAMILIES = {"mesh_desc": ("desc", MESH_DESC_ZIP), "mesh_supp": ("supp", MESH_SUPP_ZIP)}
# Disease Ontology (CC0) and Mondo (CC BY 4.0) publish OBO releases at OBO Foundry PURLs that redirect to
# the current release; the release tag is the file's own data-version line. Unchecked from the machine
# this was written on (the proxy refused the PURL host); the first acquire checks them.
DOID_URL = "https://purl.obolibrary.org/obo/doid.obo"
MONDO_URL = "https://purl.obolibrary.org/obo/mondo.obo"
# CDC NCHS posts ICD-10-CM per fiscal year as zips whose names have changed over the years and hold
# spaces ("icd10cm-Code Descriptions-2027.zip", "icd10cm-Table and Index-2027.zip"), so they are
# placed by hand and registered, like ASP. The patterns allow either spelling.
ICD10CM_CODES_ZIP = "icd10cm*descriptions*.zip"
ICD10CM_TABULAR_ZIP = "icd10cm*table*index*.zip"

SOURCES: tuple[Source, ...] = (
    Source("fda_ndc_product", "fda_ndc", FDA_NDC_ZIP, FDA_PRODUCT, "\t", r"(?i)(.*/)?product\.txt",
           anchors=("productndc",), acquire_url="https://www.accessdata.fda.gov/cder/ndctext.zip"),
    Source("fda_ndc_package", "fda_ndc", FDA_NDC_ZIP, FDA_PACKAGE, "\t", r"(?i)(.*/)?package\.txt",
           anchors=("ndcpackagecode",)),
    Source("fda_ndc_excluded_product", "fda_ndc_excluded", FDA_EXCLUDED_ZIP, FDA_PRODUCT, "\t",
           r"(?i)(.*/)?products?_excluded\.txt", anchors=("productndc",),
           acquire_url="https://www.accessdata.fda.gov/cder/ndc_excluded.zip"),
    Source("fda_ndc_excluded_package", "fda_ndc_excluded", FDA_EXCLUDED_ZIP, FDA_PACKAGE, "\t",
           r"(?i)(.*/)?packages?_excluded\.txt", anchors=("ndcpackagecode",)),
    Source("fda_nsde", "fda_nsde", "nsde*.csv", _cols("""
        item_code ndc11 proprietary_name product_type marketing_category application_number_or_citation
        dosage_form marketing_start_date marketing_end_date billing_unit inactivation_date reactivation_date
        """), anchors=("ndc11",), aliases={"application_number": "application_number_or_citation",
                                     # FDA's header since at least 2026: "Application Number or Monograph ID"
                                     "application_number_or_monograph_id": "application_number_or_citation"}),
    Source("rxnorm_rxnconso", "rxnorm", RXNORM_ZIP, RXNCONSO, "|", r"(?i)(.*/)?rxnconso\.rrf",
           header=False, trailing_delimiter=True,
           acquire_url="https://download.nlm.nih.gov/rxnorm/RxNorm_full_prescribe_current.zip"),
    Source("rxnorm_rxnsat", "rxnorm", RXNORM_ZIP, RXNSAT, "|", r"(?i)(.*/)?rxnsat\.rrf",
           header=False, trailing_delimiter=True),
    Source("rxnorm_rxnrel", "rxnorm", RXNORM_ZIP, RXNREL, "|", r"(?i)(.*/)?rxnrel\.rrf",
           header=False, trailing_delimiter=True),
    Source("cms_nadac", "cms_nadac", "nadac*.csv", _cols("""
        ndc_description ndc nadac_per_unit effective_date pricing_unit pharmacy_type_indicator otc
        explanation_code classification_for_rate_setting corresponding_generic_drug_nadac_per_unit
        corresponding_generic_drug_effective_date as_of_date
        """), anchors=("nadac_per_unit",), multi=True),
    Source("cms_asp_payment_limit", "cms_asp", "asp_payment_limit*.csv", _cols("""
        hcpcs_code short_description hcpcs_code_dosage payment_limit co_insurance_percentage vaccine_awp_pct
        vaccine_limit blood_awp_pct blood_limit clotting_factor notes
        """), anchors=("payment_limit",),
           aliases={"hcpcs": "hcpcs_code", "hcpcs_dosage": "hcpcs_code_dosage", "dosage": "hcpcs_code_dosage",
                    "vaccine_awp": "vaccine_awp_pct", "blood_awp": "blood_awp_pct",
                    "coinsurance_percentage": "co_insurance_percentage"}),
    Source("cms_asp_ndc_hcpcs", "cms_asp", "asp_ndc_hcpcs*.csv", _cols("""
        hcpcs_code short_description labeler_name drug_name ndc hcpcs_dosage pkg_size pkg_qty
        billunits billunitspkg
        """), anchors=("ndc",),
           aliases={"ndc2": "ndc", "code": "hcpcs_code", "bill_units": "billunits",
                    "bill_units_pkg": "billunitspkg", "billunits_pkg": "billunitspkg",
                    "hcpcs_code_dosage": "hcpcs_dosage"},
           alias_patterns=((r"\d{4}_code", "hcpcs_code"), (r"\d{4}_hcpcs_code", "hcpcs_code"))),
    Source("cms_mdrp_product", "cms_mdrp", "mdrp_product*.csv", _cols("""
        year quarter labeler_name ndc labeler_code product_code package_size_code drug_category
        drug_type_indicator termination_date unit_type units_per_pkg_size fda_approval_date market_date
        fda_therapeutic_equivalence_code fda_product_name clotting_factor_indicator pediatric_indicator
        package_size_intro_date purchased_product_date cod_status fda_application_number
        reactivation_date line_extension_drug_indicator
        """), anchors=("cod_status", "labeler_code")),
    Source("cms_sdud", "cms_sdud", "sdud*.csv", _cols("""
        utilization_type state labeler_code product_code package_size year quarter suppression_used
        product_name units_reimbursed number_of_prescriptions total_amount_reimbursed
        medicaid_amount_reimbursed non_medicaid_amount_reimbursed ndc
        """), anchors=("units_reimbursed",),
           aliases={"labeller_code": "labeler_code", "package_size_code": "package_size"}, multi=True),
    Source("medrt_association", "medrt", MEDRT_ZIP, _cols("""
        namespace name from_namespace from_name from_code to_namespace to_name to_code
        """), member=r"(?i)(.*/)?core_medrt_[0-9.]*_?xml\.xml", xml_record="association",
           acquire_url="https://evs.nci.nih.gov/ftp1/MED-RT/Core_MEDRT_XML.zip"),
    Source("mesh_descriptor_concept", "mesh_desc", MESH_DESC_ZIP, _cols("""
        descriptor_ui descriptor_name descriptor_class concept_ui concept_name preferred_concept_yn
        """), member=r"(?i)(.*/)?desc[0-9]{4}\.xml", xml_record="DescriptorRecord",
           xml_rows="descriptor_concepts", acquire_url=f"{MESH_URL}desc{MESH_YEAR}.zip"),
    Source("mesh_scr_concept", "mesh_supp", MESH_SUPP_ZIP, _cols("""
        supplemental_record_ui supplemental_record_name scr_class concept_ui concept_name preferred_concept_yn
        """), member=r"(?i)(.*/)?supp[0-9]{4}\.xml", xml_record="SupplementalRecord",
           xml_rows="scr_concepts", acquire_url=f"{MESH_URL}supp{MESH_YEAR}.zip"),
    Source("mesh_scr_heading", "mesh_supp", MESH_SUPP_ZIP, _cols("""
        supplemental_record_ui descriptor_ui descriptor_name qualifier_ui qualifier_name
        """), member=r"(?i)(.*/)?supp[0-9]{4}\.xml", xml_record="SupplementalRecord", xml_rows="scr_headings"),
    Source("doid_term", "doid", "doid*.obo", _cols("ontology_version term_id tag value qualifiers comment"),
           header=False, line_rows="obo_tags", acquire_url=DOID_URL),
    Source("mondo_term", "mondo", "mondo*.obo", _cols("ontology_version term_id tag value qualifiers comment"),
           header=False, line_rows="obo_tags", acquire_url=MONDO_URL),
    Source("icd10cm_order", "icd10cm", ICD10CM_CODES_ZIP, _cols("""
        order_number code header_flag short_description long_description
        """), member=r"(?i)(.*/)?icd10cm[-_ ]+order[-_ ]+[0-9]{4}\.txt", header=False, line_rows="icd10cm_order"),
    Source("icd10cm_tabular", "icd10cm_tabular", ICD10CM_TABULAR_ZIP, _cols("""
        chapter_number chapter_title section_id section_title category_code category_title
        """), member=r"(?i)(.*/)?icd10cm[-_ ]+tabular[-_ ]+[0-9]{4}\.xml", xml_record="chapter", xml_rows="icd10cm_chapter"),
)
BY_TABLE = {s.table: s for s in SOURCES}

# File families that every build of a snapshot on or after the date must have loaded, in that
# snapshot or an earlier one. A family that is still missing fails the build before gold, and
# bq-load and bq-check refuse it. On 2026-12-15 MED-RT and MeSH had been downloaded only into a
# trial data folder, and the shared build quietly made their tables empty and published them.
# The other dates: the 2026-12-14 weekly refresh found an earlier copy of the FDA, NSDE, RxNorm and
# Medicaid files, and the runbook records the ASP files in the 2026-12-05 and 12-08 snapshots, so
# all were loaded by 2026-12-13. The FDA excluded file is left out until its load is confirmed.
# Add a family here once its first snapshot lands in the shared data folder.
EXPECTED_FROM: dict[str, date] = {
    "fda_ndc": date(2026, 12, 13),
    "fda_nsde": date(2026, 12, 13),
    "rxnorm": date(2026, 12, 13),
    "cms_nadac": date(2026, 12, 13),
    "cms_asp": date(2026, 12, 13),
    "cms_mdrp": date(2026, 12, 13),
    "cms_sdud": date(2026, 12, 13),
    "medrt": date(2026, 12, 14),
    "mesh_desc": date(2026, 12, 14),
    "mesh_supp": date(2026, 12, 14),
}


def family_tables() -> dict[str, list[str]]:
    """Each file family's bronze tables, in SOURCES order."""
    out: dict[str, list[str]] = {}
    for s in SOURCES:
        out.setdefault(s.family, []).append(s.table)
    return out


def find_files(snap_dir: Path, pattern: str) -> list[Path]:
    snap_dir = Path(snap_dir)
    if not snap_dir.exists():
        return []
    return sorted(p for p in snap_dir.iterdir()
                  if p.is_file() and fnmatch.fnmatch(p.name.lower(), pattern.lower()))


def matched_patterns() -> set[str]:
    return {s.pattern for s in SOURCES}


def family_patterns() -> dict[str, list[str]]:
    """Each file family's glob patterns, in SOURCES order."""
    out: dict[str, list[str]] = {}
    for s in SOURCES:
        if s.pattern not in out.setdefault(s.family, []):
            out[s.family].append(s.pattern)
    return out


def family_of(file_name: str) -> str | None:
    """The family a delivered file belongs to, or None when no source reads it."""
    name = file_name.lower()
    for family, patterns in family_patterns().items():
        if any(fnmatch.fnmatch(name, p.lower()) for p in patterns):
            return family
    return None


class LicensedSourceError(ValueError):
    """A file from RxNorm's full release or the UMLS, which need a UMLS licence."""


_RXNORM_LIKE = re.compile(r"(?i)^(rxnorm|umls|mrconso|mrsat|mrrel)")
_UMLS_MEMBER = re.compile(r"(?i)(^|/)mr[a-z]+\.rrf$")


def check_licence_free(snap_dir: Path) -> None:
    """Refuse any RxNorm or UMLS file other than the Current Prescribable Content.

    The owner's rule (2026-12-05): use only the licence-free part of RxNorm.
    NLM releases the prescribable subset without licence restrictions; the full
    RxNorm release and the UMLS need a UMLS licence and carry proprietary
    sources (Multum, Gold Standard, FDB, Micromedex) that must not be
    republished. Only ``RXNORM_ZIP`` is ever read, so a full release placed by
    mistake would be ignored anyway; this makes the mistake loud instead.
    """
    snap_dir = Path(snap_dir)
    if not snap_dir.exists():
        return
    bad = []
    for p in sorted(snap_dir.iterdir()):
        if not p.is_file() or not _RXNORM_LIKE.match(p.name):
            continue
        if not fnmatch.fnmatch(p.name.lower(), RXNORM_ZIP.lower()):
            bad.append(p.name)
            continue
        with zipfile.ZipFile(p) as z:
            bad += [f"{p.name}:{m}" for m in z.namelist() if _UMLS_MEMBER.search(m)]
    if bad:
        raise LicensedSourceError(
            "only RxNorm's Current Prescribable Content (RxNorm_full_prescribe_*.zip) may be used; "
            f"remove these licensed files: {bad}")
