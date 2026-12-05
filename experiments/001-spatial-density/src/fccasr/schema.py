"""Record layouts of the FCC Antenna Structure Registration public access files.

Transcribed from the FCC's published SQL table definitions,
https://www.fcc.gov/sites/default/files/asr_sql_table_definitions_3.txt
(file marked "upated 02/12/2019", HTTP Last-Modified 31 Mar 2023), and the
code table https://www.fcc.gov/sites/default/files/pubacc_asr_codes_data_elem.pdf.

Field order matters: each ``xx.dat`` line is pipe-separated in this order, with
no trailing separator (FCC, "ULS Database Public Access Files").
"""

from __future__ import annotations

import re
from dataclasses import dataclass

SOURCE_DDL_URL = "https://www.fcc.gov/sites/default/files/asr_sql_table_definitions_3.txt"
SOURCE_CODES_URL = "https://www.fcc.gov/sites/default/files/pubacc_asr_codes_data_elem.pdf"


@dataclass(frozen=True)
class Field:
    name: str
    sql_type: str  # as written in the FCC DDL, e.g. "char(10)", "numeric(4,1)"

    @property
    def kind(self) -> str:
        """Logical type used by silver and BigQuery: string, int, decimal, date, timestamp."""
        t = self.sql_type.lower()
        if t == "datetime":
            return "timestamp"
        if t == "int":
            return "int"
        m = re.fullmatch(r"numeric\((\d+),(\d+)\)", t)
        if m:
            return "int" if m.group(2) == "0" else "decimal"
        if t in ("char(10)", "varchar(10)") and "date" in self.name:
            return "date"
        return "string"

    @property
    def scale(self) -> int:
        m = re.fullmatch(r"numeric\((\d+),(\d+)\)", self.sql_type.lower())
        return int(m.group(2)) if m else 0


def _f(spec: str) -> tuple[Field, ...]:
    out = []
    for line in spec.strip().splitlines():
        if not line.strip():
            continue
        name, sql_type = line.split()
        out.append(Field(name.lower(), sql_type.lower()))
    return tuple(out)


_COMMON = """
record_type char(2)
content_indicator char(3)
file_number char(8)
registration_number char(7)
unique_system_identifier numeric(9,0)
"""

LAYOUTS: dict[str, tuple[Field, ...]] = {
    "AT": _f(_COMMON + """
attachment_code char(1)
description varchar(60)
date char(10)
"""),
    "CO": _f(_COMMON + """
coordinate_type char(1)
latitude_degrees int
latitude_minutes int
latitude_seconds numeric(4,1)
latitude_direction char(1)
latitude_total_seconds numeric(8,1)
longitude_degrees int
longitude_minutes int
longitude_seconds numeric(4,1)
longitude_direction char(1)
longitude_total_seconds numeric(8,1)
array_tower_position int
array_total_tower int
"""),
    "DE": _f("""
record_type char(2)
faa_study_number varchar(20)
circular_number varchar(10)
latitude_degrees int
latitude_minutes int
latitude_seconds numeric(4,2)
latitude_direction char(1)
latitude_total_seconds numeric(8,2)
longitude_degrees int
longitude_minutes int
longitude_seconds numeric(4,2)
longitude_direction char(1)
longitude_total_seconds numeric(8,2)
height_ground_elevation numeric(5,1)
height_overall_structure numeric(6,1)
height_overall_amsl numeric(6,1)
faa_date_issued char(10)
faa_date_keyed char(10)
faa_date_expiration char(10)
date_action char(10)
date_faa_final char(10)
city varchar(20)
state_code char(2)
business_name varchar(200)
first_name varchar(20)
middle_initial char(1)
last_name varchar(20)
suffix char(3)
faa_emi_flag char(1)
version int
"""),
    "DP": _f("""
record_type char(2)
faa_study_number varchar(20)
faa_chapter_code varchar(14)
specification_option int
"""),
    "DR": _f("""
record_type char(2)
faa_study_number varchar(20)
date_keyed char(10)
sequence_number int
remark_text varchar(255)
"""),
    "EN": _f(_COMMON + """
entity_type char(1)
entity_type_code char(1)
entity_type_other varchar(80)
licensee_id char(9)
entity_name varchar(200)
first_name varchar(20)
mi char(1)
last_name varchar(20)
suffix char(3)
phone varchar(10)
fax varchar(10)
internet_address varchar(50)
street_address varchar(35)
street_address2 varchar(35)
po_box varchar(20)
city varchar(20)
state char(2)
zip_code char(9)
attention varchar(35)
frn char(10)
"""),
    "HS": _f(_COMMON + """
date char(10)
description varchar(50)
"""),
    "RA": _f(_COMMON + """
application_purpose char(2)
previous_purpose char(2)
input_source_code char(1)
status_code char(1)
date_entered char(10)
date_received char(10)
date_issued char(10)
date_constructed char(10)
date_dismantled char(10)
date_action char(10)
archive_flag_code char(1)
version int
signature_first_name varchar(20)
signature_middle_initial char(1)
signature_last_name varchar(20)
signature_suffix varchar(3)
signature_title varchar(40)
invalid_signature char(1)
structure_street_address varchar(80)
structure_city varchar(20)
structure_state_code char(2)
county_code char(5)
zip_code varchar(9)
height_of_structure numeric(5,1)
ground_elevation numeric(6,1)
overall_height_above_ground numeric(6,1)
overall_height_amsl numeric(6,1)
structure_type char(7)
date_faa_determination_issued char(10)
faa_study_number varchar(20)
faa_circular_number varchar(10)
specification_option int
painting_and_lighting varchar(100)
mark_light_code varchar(2)
mark_light_other varchar(30)
faa_emi_flag char(1)
nepa_flag char(1)
date_signed char(10)
signature_last_or varchar(20)
signature_first_or varchar(20)
signature_mi_or char(1)
signature_suffix_or varchar(3)
title_signed_or varchar(40)
date_signed_or char(10)
"""),
    "RE": _f(_COMMON + """
remark_type char(3)
date_keyed char(10)
sequence_number int
remark_text varchar(255)
"""),
    "RS": _f(_COMMON + """
reason_type char(1)
reason_description varchar(50)
reason_comment varchar(255)
reason_date char(10)
"""),
    "SC": _f(_COMMON + """
date_keyed char(10)
sequence_number int
remark_text varchar(255)
"""),
    "EC": _f(_COMMON + """
waiver_flag char(1)
other_federal_flag char(1)
fed_lands_type char(1)
fed_agency_name varchar(55)
national_notice_date datetime
env_assessment_flag char(1)
env_cert_flag char(1)
env_cert_basis char(1)
local_notice_date datetime
"""),
}

# Which record types each zip family contains (FCC, "ULS Database Public Access Files").
FAMILIES: dict[str, dict] = {
    "reg": {"zip": "r_tower.zip", "records": ("RA", "EN", "CO", "RE", "SC", "HS")},
    "app": {"zip": "a_tower.zip", "records": ("RA", "RS", "EN", "EC", "CO", "RE", "SC", "HS", "AT")},
    "det": {"zip": "d_tower.zip", "records": ("DE", "DP", "DR")},
}

COMPLETE_FILE_BASE_URL = "https://data.fcc.gov/download/pub/uls/complete/"


def table_name(family: str, record_type: str) -> str:
    """Bronze and silver table name, e.g. ``reg_ra``."""
    return f"{family}_{record_type.lower()}"


def all_tables() -> list[tuple[str, str, str]]:
    """(table, family, record_type) for every table the pipeline produces in bronze."""
    return [
        (table_name(fam, rt), fam, rt)
        for fam, spec in FAMILIES.items()
        for rt in spec["records"]
    ]


# Code meanings, from the FCC code table. Folded into gold dimensions (no snowflake).
STATUS_CODES = {
    "A": "Canceled", "C": "Constructed", "D": "Dismissed", "G": "Granted",
    "I": "Dismantled", "N": "Inactive", "O": "Owner removed", "P": "Pending",
    "R": "Returned", "T": "Terminated", "W": "Withdrawn",
}
APPLICATION_PURPOSES = {
    "AM": "Amendment of a pending application", "AU": "Administrative update",
    "CA": "Cancellation of a registered, unconstructed structure",
    "DI": "Notification of dismantlement", "DU": "Duplicate registration document",
    "MD": "Modification of a registered structure", "NE": "New registration",
    "NT": "Notification of construction", "OC": "Ownership change",
    "RE": "Registration of a replacement structure", "WD": "Withdrawal of a pending application",
}
CONTACT_TYPES = {"O": "Owner", "R": "Representative", "A": "Assignor"}
ENTITY_TYPES = {
    "O": "Consortium", "C": "Corporation", "D": "General partnership", "G": "Government entity",
    "I": "Individual", "L": "Limited liability company", "F": "Limited liability partnership",
    "E": "Limited partnership", "H": "Other", "T": "Trust", "U": "Unincorporated association",
}
COORDINATE_TYPES = {"T": "Tower", "A": "Array"}
CONTENT_INDICATORS = {"APP": "Application", "REG": "Registration"}
INPUT_SOURCE_CODES = {"D": "Diskette", "I": "Interactive", "M": "Manual"}
ARCHIVE_FLAGS = {"C": "Current", "A": "Archive"}
SPECIFICATION_OPTIONS = {"1": "FAA Chapters", "2": "FAA Chapters", "3": "FAA Chapters",
                         "4": "FCC Paragraphs"}
SIGNATURE_VALIDITY = {"N": "Invalid", "Y": "Valid"}
REASON_TYPES = {"D": "Dismissal", "R": "Return"}
ATTACHMENT_CODES = {
    "C": "Confidential", "E": "Environmental Assessment", "F": "Finding of No Significant Impact",
    "I": "Environmental Impact Statement", "N": "NEPA", "O": "Other", "R": "Record of Decision",
    "W": "Waiver",
}

# Code tables a column description can cite by name (bigquery/columns.yml, ``codes:``).
CODE_TABLES = {
    "status": STATUS_CODES, "application_purpose": APPLICATION_PURPOSES,
    "contact_type": CONTACT_TYPES, "entity_type": ENTITY_TYPES,
    "coordinate_type": COORDINATE_TYPES, "content_indicator": CONTENT_INDICATORS,
    "input_source": INPUT_SOURCE_CODES, "archive_flag": ARCHIVE_FLAGS,
    "specification_option": SPECIFICATION_OPTIONS, "signature_validity": SIGNATURE_VALIDITY,
    "reason_type": REASON_TYPES, "attachment_code": ATTACHMENT_CODES,
}

# Structure types, from the FCC Form 854 instructions (item 39),
# https://www.fcc.gov/sites/default/files/form854.pdf. Array codes carry digits
# on both sides: in "NNTANN" the first NN is the number of towers and the
# optional second NN this tower's position, so "3TA2" is the second tower of a
# three-tower array (FCC, https://wireless.fcc.gov/uls/releases/da99-1543.doc).
# The guyed, lattice and monopole forms are "3GTA2", "3LTA2", "3MTA2".
# "NTOWER" is written e.g. "2TOWER" (2 structures).
STRUCTURE_TYPES = {
    "B": "Building", "BANT": "Building with antenna on top", "BMAST": "Building with mast",
    "BPIPE": "Building with pipe", "BPOLE": "Building with pole", "BRIDG": "Bridge",
    "BTWR": "Building with tower", "GTOWER": "Guyed structure used for communication",
    "LTOWER": "Lattice tower", "MAST": "Mast", "MTOWER": "Monopole", "PIPE": "Pipe",
    "POLE": "Pole", "RIG": "Oil or other rig", "SIGN": "Sign or billboard", "SILO": "Silo",
    "STACK": "Smoke stack", "TANK": "Tank", "TOWER": "Free-standing or guyed tower",
    "TREE": "Tree", "UPOLE": "Utility pole or tower", "UTOWER": "Unguyed free-standing tower",
}
_ARRAY_TYPES = {"GTA": "Guyed tower array", "LTA": "Lattice tower array",
                "MTA": "Monopole array", "TA": "Antenna tower array"}


# Groups for the viewer's type filter, in display order. A label not listed here
# (an "Other (CODE)" fallback) falls into "Other structures".
STRUCTURE_GROUPS = ["Towers", "Tower arrays", "Poles and masts", "On buildings", "Other structures", "Unknown"]
_GROUP_OF = {
    **dict.fromkeys(["Free-standing or guyed tower", "Guyed structure used for communication", "Lattice tower",
                     "Monopole", "Unguyed free-standing tower"], "Towers"),
    **dict.fromkeys([*_ARRAY_TYPES.values(), "Multiple structures"], "Tower arrays"),
    **dict.fromkeys(["Pole", "Mast", "Pipe", "Utility pole or tower"], "Poles and masts"),
    **dict.fromkeys(["Building", "Building with antenna on top", "Building with mast", "Building with pipe",
                     "Building with pole", "Building with tower"], "On buildings"),
    "Unknown": "Unknown",
}


def structure_group(label: str) -> str:
    """The viewer's group for a label from ``structure_type_label``."""
    return _GROUP_OF.get(label, "Other structures")


def structure_type_label(code: str | None) -> str:
    """Readable structure type, folding array and multiple-structure codes together."""
    if not code:
        return "Unknown"
    code = code.strip().upper()
    if code in STRUCTURE_TYPES:
        return STRUCTURE_TYPES[code]
    m = re.fullmatch(r"\d+(GTA|LTA|MTA|TA)\d*", code)
    if m:
        return _ARRAY_TYPES[m.group(1)]
    if re.fullmatch(r"\d+[A-Z]+", code):
        return "Multiple structures"
    return f"Other ({code})"
