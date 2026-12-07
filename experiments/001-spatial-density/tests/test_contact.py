"""#64: published owner and licensee names that hold an email, a phone number or a PO box
are withheld, by the same predicates that withhold Individual and missing types."""
import importlib.util
from pathlib import Path

import duckdb
import pytest

from fccasr import contact
from fccasr import silver as asr_silver
from fccasr.uls import silver as uls_silver

# Made-up values only. (name, withheld) for a business entity type.
NAMES = [
    ("EXAMPLE TOWERS INC", False),
    ("1200 SIXTH STREET L.L.C.", False),          # street-like business names stay (DHK, 2026-12-07)
    ("3 WAY OIL CO", False),
    ("100 MAIN ST TOWER LLC", False),
    ("AT&T MOBILITY", False),
    ("EXAMPLE CO 0000000001", False),             # a bare 10-digit run is an FRN, not a phone
    ("BOXWOOD PARTNERS", False),
    ("EXAMPLE CO JANE@EXAMPLE.COM", True),
    ("EXAMPLE CO jane.doe@mail.example.org", True),
    ("EXAMPLE CO (555) 555-0100", True),
    ("EXAMPLE CO 555-555-0100", True),
    ("EXAMPLE CO 555.555.0100", True),
    ("EXAMPLE CO TEL 5555550100", True),
    ("EXAMPLE CO PO BOX 12", True),
    ("EXAMPLE CO P.O. Box 12 EXAMPLEVILLE KS", True),
    ("EXAMPLE CO POST OFFICE BOX 12", True),
    (None, False),
]


def _run(con, predicate: str, **cols):
    names = ", ".join(f"?::varchar as {c}" for c in cols)
    return con.execute(f"select {predicate} from (select {names}) t", list(cols.values())).fetchone()[0]


@pytest.mark.parametrize("name,withheld", NAMES)
def test_holds_contact(name, withheld):
    got = _run(duckdb.connect(), contact.holds_contact("n"), n=name)
    assert bool(got) is withheld


@pytest.mark.parametrize("name,withheld", NAMES)
def test_asr_owner_name_withheld_for_contact_text(name, withheld):
    got = _run(duckdb.connect(), asr_silver.owner_name_withheld("t"), entity_type_code="C", entity_name=name)
    assert bool(got) is withheld


@pytest.mark.parametrize("name,withheld", NAMES)
def test_uls_licensee_name_withheld_for_contact_text(name, withheld):
    got = _run(duckdb.connect(), uls_silver.licensee_name_withheld("t", "n"), t="C", n=name)
    assert bool(got) is withheld


def test_type_rules_still_withhold_without_contact_text():
    con = duckdb.connect()
    for code in ("I", None, ""):
        assert _run(con, asr_silver.owner_name_withheld("t"), entity_type_code=code, entity_name="EXAMPLE CO") is True
        assert _run(con, uls_silver.licensee_name_withheld("t", "n"), t=code, n="EXAMPLE CO") is True


def test_contact_scan_uses_the_same_patterns():
    path = Path(__file__).parents[1] / "checks" / "contact_scan.py"
    spec = importlib.util.spec_from_file_location("contact_scan", path)
    scan = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scan)
    for key, pattern in contact.NAME_WITHHELD_PATTERNS.items():
        assert scan.PATTERNS[key] == pattern


def test_built_gold_has_no_contact_text_in_names(q):
    assert q(f"select count(*) from '$root/gold/dim_owner.parquet' where {contact.holds_contact('entity_name')}") \
        == [(0,)]
