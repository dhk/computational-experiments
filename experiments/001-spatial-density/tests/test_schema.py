from fccasr.schema import FAMILIES, LAYOUTS, Field, all_tables


def test_every_record_type_starts_with_record_type():
    for rt, layout in LAYOUTS.items():
        assert layout[0].name == "record_type", rt


def test_field_counts_match_fcc_ddl():
    # Counted from asr_sql_table_definitions_3.txt.
    expected = {"AT": 8, "CO": 18, "DE": 30, "DP": 4, "DR": 5, "EN": 25, "HS": 7,
                "RA": 49, "RE": 9, "RS": 9, "SC": 8, "EC": 14}
    assert {rt: len(f) for rt, f in LAYOUTS.items()} == expected


def test_ra_layout_anchors():
    names = [f.name for f in LAYOUTS["RA"]]
    assert names[:6] == ["record_type", "content_indicator", "file_number", "registration_number",
                         "unique_system_identifier", "application_purpose"]
    assert names[-1] == "date_signed_or"
    assert names.index("status_code") == 8


def test_kinds():
    assert Field("date_entered", "char(10)").kind == "date"
    assert Field("unique_system_identifier", "numeric(9,0)").kind == "int"
    assert Field("latitude_seconds", "numeric(4,1)").kind == "decimal"
    assert Field("national_notice_date", "datetime").kind == "timestamp"
    assert Field("registration_number", "char(7)").kind == "string"
    assert Field("zip_code", "char(9)").kind == "string"


def test_families_cover_every_layout():
    used = {rt for spec in FAMILIES.values() for rt in spec["records"]}
    assert used == set(LAYOUTS)
    assert len(all_tables()) == 18
