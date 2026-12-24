"""NIC bulk file families, column names and code lists.

Code lists were checked on 2026-12-05 against the FFIEC "NPW Data Dictionary"
(https://www.ffiec.gov/npw/StaticData/DataDownload/NPW%20Data%20Dictionary.pdf)
and the column names against the 2026-12-04 bulk files. Earlier sources:

* File names: https://github.com/mplosser/data_nic and
  https://andenick.github.io/bank-data-dictionary/NIC_STRUCTURE_GUIDE/
* Field meanings and codes: the andenick guide above, which cites the official
  dictionary (Document Version 2.0, Rev. 4/25), and its code list page
  https://andenick.github.io/bank-data-dictionary/data/nic_code_lists/

Column names are matched case-insensitively after stripping a byte-order mark,
a leading ``#`` and surrounding quotes or spaces. Where a name is unverified or
known to vary, each logical column lists its aliases; the first one present wins.
"""

from __future__ import annotations

from dataclasses import dataclass

# File families. ``stem`` is matched case-insensitively against the file name
# without extension, for both .zip and .csv.
@dataclass(frozen=True)
class Family:
    key: str
    stem: str
    table: str          # bronze table
    nic_file: str | None = None  # value of bronze.nic_file for attribute files


FAMILIES = (
    Family("active", "CSV_ATTRIBUTES_ACTIVE", "attributes", "active"),
    Family("closed", "CSV_ATTRIBUTES_CLOSED", "attributes", "closed"),
    Family("branches", "CSV_ATTRIBUTES_BRANCHES", "attributes", "branch"),
    Family("relationships", "CSV_RELATIONSHIPS", "relationships"),
    Family("transformations", "CSV_TRANSFORMATIONS", "transformations"),
)
BRONZE_TABLES = ("attributes", "relationships", "transformations")
LINEAGE = ("snapshot_date", "nic_file", "source_file", "source_sha256", "source_line", "_extra_fields")

# Logical column -> candidate source names (first present wins).
ATTR = {
    "id_rssd": ("ID_RSSD",),
    "start_int": ("DT_START",),
    "start_ts": ("D_DT_START",),
    "end_int": ("DT_END",),
    "end_ts": ("D_DT_END",),
    "legal_name": ("NM_LGL",),
    "short_name": ("NM_SHORT",),
    "entity_type": ("ENTITY_TYPE",),
    "charter_type_cd": ("CHTR_TYPE_CD",),
    "primary_federal_regulator": ("PRIM_FED_REG",),
    "bhc_ind": ("BHC_IND",),
    "fhc_ind": ("FHC_IND",),
    "broad_reg_cd": ("BROAD_REG_CD",),
    "est_type_cd": ("EST_TYPE_CD",),
    "org_type_cd": ("ORG_TYPE_CD",),
    "reason_term_cd": ("REASON_TERM_CD",),
    "exist_term_int": ("DT_EXIST_TERM",),
    "exist_term_ts": ("D_DT_EXIST_TERM",),
    "open_int": ("DT_OPEN",),
    "open_ts": ("D_DT_OPEN",),
    "head_office_rssd": ("ID_RSSD_HD_OFF",),
    "fdic_cert": ("ID_FDIC_CERT",),
    "occ_id": ("ID_OCC",),
    "ncua_id": ("ID_NCUA",),
    "lei": ("ID_LEI",),
    # Unverified names: carried if present, null otherwise.
    "city": ("CITY",),
    "state": ("STATE_ABBR_NM", "STATE_ABBR", "STATE"),
    "country": ("CNTRY_NM", "COUNTRY"),
    "street_line1": ("STREET_LINE1",),
    "street_line2": ("STREET_LINE2",),
    "zip": ("ZIP_CD", "ZIP"),
}

REL = {
    "parent_rssd": ("ID_RSSD_PARENT",),
    "offspring_rssd": ("ID_RSSD_OFFSPRING",),
    "start_int": ("DT_START",),
    "start_ts": ("D_DT_START",),
    "end_int": ("DT_END",),
    "end_ts": ("D_DT_END",),
    "reln_lvl": ("RELN_LVL",),
    "ctrl_ind": ("CTRL_IND",),
    "pct_equity": ("PCT_EQUITY",),
    "pct_equity_bracket": ("PCT_EQUITY_BRACKET",),
    "equity_ind": ("EQUITY_IND",),
    "reg_ind": ("REG_IND",),
    "fc_ind": ("FC_IND",),
    "reason_term_reln": ("REASON_TERM_RELN",),
    "other_basis_ind": ("OTHER_BASIS_IND",),
}

TRANS = {
    # The andenick guide spells the predecessor column ID_RSSD_PRECESSOR and
    # warns that this is the Fed's own spelling; accept either.
    "predecessor_rssd": ("ID_RSSD_PREDECESSOR", "ID_RSSD_PRECESSOR"),
    "successor_rssd": ("ID_RSSD_SUCCESSOR",),
    "trans_int": ("DT_TRANS",),
    "trans_ts": ("D_DT_TRANS",),
    "trnsfm_cd": ("TRNSFM_CD",),
    "acct_method": ("ACCT_METHOD",),
}

# Columns never carried into silver, for any entity: matched as substrings of
# the normalised source column name.
CONTACT_PATTERNS = ("PHONE", "FAX", "EMAIL", "E_MAIL", "TEL_")
# Address columns kept in silver only for depository institutions and branches.
ADDRESS_COLUMNS = ("street_line1", "street_line2", "zip")
DEPOSITORY_CHARTERS = (200, 250, 300, 310, 320, 330, 340)

END_OF_TIME = "99991231"

# Code lists, from the FFIEC NPW Data Dictionary (wording shortened).
TRNSFM = {
    1: "Charter discontinued (merger or purchase and assumption)",
    5: "Split",
    7: "Sale of assets",
    9: "Charter retained (merger or purchase and assumption)",
    50: "Failure, government assistance provided",
}
ACCT_METHOD = {0: "Not applicable", 1: "Pooling of interests or entities under common control", 2: "Purchase or acquisition"}
RELN_LVL = {1: "Direct", 2: "Indirect", 3: "2G3 (repealed 1996)", 4: "Debt previously contracted"}
CTRL_IND = {0: "Not applicable", 1: "Controlled", 2: "Non-controlled"}
EQUITY_IND = {0: "Other basis", 1: "Exact percentage", 2: "Percentage bracket"}
REASON_TERM = {
    0: "Not applicable or entity continues",
    1: "Voluntary liquidation",
    2: "Closure",
    3: "Inactive or no longer regulated",
    4: "Failure, entity continues",
    5: "Failure, entity ceases",
}
BHC_IND = {
    0: "Not applicable (not a BHC)",
    1: "Bank holding company",
    2: "Not a BHC, but controls a grandfathered non-bank bank",
}
FHC_IND = {0: "Not applicable (not an FHC)", 1: "Financial holding company", 2: "SLHC designated as an FHC"}
REG_IND = {1: "Regulated", 2: "Unregulated"}
FC_IND = {0: "Not applicable", 1: "Consolidated", 2: "Not consolidated"}
REASON_TERM_RELN = {
    0: "Not applicable (relationship continues)",
    1: "Ended for another reason, no remaining basis",
    2: "Parent sold or transferred all control",
    3: "Offspring liquidated or merged",
    4: "Control fell below the reporting threshold",
    5: "Parent ceased to be controlled or reportable",
    6: "Change to regulatory reporting criteria",
}
OTHER_BASIS_IND = {
    0: "Other is not a basis", 1: "Other basis of control (management contract, directors, fiduciary)",
    2: "Non-voting equity", 3: "Voting securities in a merchant banking or insurance investment",
    4: "Subordinated debt", 5: "Limited partnership", 6: "Subordinated debt and non-voting equity",
    7: "Subordinated debt and limited partnership", 8: "Assets in a merchant banking or insurance investment",
    9: "Total equity in a merchant banking or insurance investment",
}
CHARTER_TYPE = {
    0: "Not applicable (branch)",
    110: "Government agency or GSE",
    200: "Commercial bank",
    250: "Non-deposit trust company",
    300: "Savings bank",
    310: "Savings and loan association",
    320: "Cooperative bank",
    330: "Credit union",
    340: "Industrial bank",
    400: "Edge or Agreement corporation",
    500: "Holding company only",
    550: "Insurance broker, agent or insurer",
    610: "Employee stock ownership plan or trust",
    700: "Securities broker or dealer",
    710: "Utility or power co-generator",
    720: "Other non-depository",
}
EST_TYPE = {
    1: "Head office", 2: "Full-service branch", 3: "Limited-service branch", 5: "Agency",
    6: "Back-office money operation", 7: "Military facility", 8: "Super agency",
    9: "Limited super agency", 11: "Check processing center", 12: "Other non-deposit facility",
    13: "Loan production office", 14: "Foreign bank representative office",
    15: "Non-U.S. branch managed by a U.S. branch or agency",
    16: "Non-U.S. branch managed by several U.S. branches or agencies (pseudo branch)",
    17: "Non-bank office or division", 18: "Trust-only office", 19: "Electronic banking facility",
}
ENTITY_TYPE = {
    "AGB": "Banking Agreement corporation", "AGI": "Investment Agreement corporation",
    "BHC": "Bank holding company", "CPB": "Cooperative bank", "CSA": "Covered savings institution",
    "DBR": "Domestic branch of a U.S. bank", "DEO": "Other domestic entity", "DPS": "Data processing servicer",
    "EBR": "Domestic branch of an Edge corporation", "EDB": "Banking Edge corporation",
    "EDI": "Investment Edge corporation", "FBH": "Foreign banking organization treated as a BHC",
    "FBK": "Foreign bank", "FBO": "Foreign banking organization", "FCU": "Federal credit union",
    "FEO": "Other foreign entity", "FHD": "Financial holding company (domestic BHC)",
    "FHF": "Financial holding company (foreign banking organization)", "FNC": "Finance company",
    "FSB": "Federal savings bank", "IBK": "International banking entity of a U.S. depository",
    "IBR": "Foreign branch of a U.S. bank", "IHC": "Intermediate holding company",
    "IFB": "Insured federal branch of a foreign bank", "INB": "International non-bank subsidiary",
    "ISB": "Insured state branch of a foreign bank", "MTC": "Member non-deposit trust company",
    "NAT": "National bank", "NMB": "State non-member bank", "NTC": "Non-member non-deposit trust company",
    "NYI": "New York investment company", "PST": "Pseudo branch (FFIEC 002 reporting)",
    "REP": "Representative office", "SAL": "Savings and loan association",
    "SBD": "Securities broker or dealer", "SCU": "State credit union",
    "SLHC": "Savings and loan holding company", "SMB": "State member bank", "SSB": "State savings bank",
    "TWG": "Non-U.S. branch managed by a U.S. branch or agency (TWIG)",
    "UFA": "Uninsured federal agency of a foreign bank", "UFB": "Uninsured federal branch of a foreign bank",
    "USA": "Uninsured state agency of a foreign bank", "USB": "Uninsured state branch of a foreign bank",
}

CODE_TABLES = {
    "trnsfm": TRNSFM, "acct_method": ACCT_METHOD, "reln_lvl": RELN_LVL, "ctrl_ind": CTRL_IND,
    "equity_ind": EQUITY_IND, "reason_term": REASON_TERM, "charter_type": CHARTER_TYPE,
    "est_type": EST_TYPE, "entity_type": ENTITY_TYPE, "bhc_ind": BHC_IND, "fhc_ind": FHC_IND,
    "reg_ind": REG_IND, "fc_ind": FC_IND, "reason_term_reln": REASON_TERM_RELN, "other_basis_ind": OTHER_BASIS_IND,
}


def normalise_header(name: str) -> str:
    """Upper-case a source header, dropping a BOM, a leading '#', quotes and spaces."""
    n = name.replace("﻿", "").strip().strip('"').strip()
    n = n.lstrip("#").strip()
    return n.upper().replace(" ", "_")
