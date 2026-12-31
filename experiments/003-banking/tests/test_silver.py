from datetime import date


def test_entity_types_and_status(q):
    rows = q("select id_rssd, status, entity_type_desc, charter_type_cd, fdic_cert, lei, source_valid_to "
             "from '{root}/silver/entity/2026-08-12.parquet' order by id_rssd")
    by_id = {r[0]: r for r in rows}
    assert set(by_id) == {1001, 1002, 1003, 1004, 2001, 2002, 2003, 3001}
    assert by_id[1001][1:] == ("active", "National bank", 200, 50001, "5493000EXAMPLE000001", None)
    assert by_id[1002][1] == "closed" and by_id[1002][6] == date(2026, 7, 15)
    assert by_id[2001][4] is None and by_id[2001][5] is None  # 0 means none
    assert by_id[3001][1] == "branch"


def test_cp1252_name_decoded(q):
    assert q("select legal_name from '{root}/silver/entity/2026-08-12.parquet' where id_rssd = 1004") == [
        ("EXEMPLÉ TRUST COMPANY",)]


def test_street_address_only_for_banks_and_branches(q):
    rows = dict(q("select id_rssd, street_line1 from '{root}/silver/entity/2026-08-12.parquet'"))
    assert rows[1001] == "1 MAIN ST" and rows[3001] == "200 WASHINGTON ST" and rows[1004] == "77 LAKE ST"
    assert rows[2001] is None and rows[2003] is None  # holding companies


def test_no_contact_columns_after_bronze(root):
    import pyarrow.parquet as pq
    for p in list((root / "silver").rglob("*.parquet")) + list((root / "gold").rglob("*.parquet")):
        for name in pq.read_schema(p).names:
            assert not any(k in name.lower() for k in ("phone", "fax", "email")), (p, name)


def test_relationship_dates_both_formats_and_open_end(q):
    rows = q("select parent_rssd, offspring_rssd, valid_from, valid_to, is_current, controlled, reln_lvl_desc "
             "from '{root}/silver/relationship/2026-08-12.parquet' order by all")
    assert (2002, 1001, date(2001, 1, 1), None, True, True, "Direct") in rows
    assert (2003, 1002, date(1998, 5, 1), date(2026, 7, 15), False, True, "Direct") in rows
    assert (2001, 1001, date(2005, 3, 1), None, True, True, "Indirect") in rows


def test_rejects_name_every_problem(q):
    rows = q("select snapshot_date, table_name, column_name, raw_value, reason "
             "from '{root}/silver/rejects/*.parquet' order by all")
    assert rows == [
        (date(2026, 6, 30), "relationship", "valid_to", "2005-01-01", "row dropped: end before start"),
        (date(2026, 8, 12), "transformation", "event_date", "20261340", "unparseable"),
        (date(2026, 8, 12), "transformation", None, None, "row dropped: missing predecessor or date"),
    ]


def test_transformation_decoded(q):
    rows = q("select predecessor_rssd, successor_rssd, event_date, trnsfm_desc, is_failure "
             "from '{root}/silver/transformation/2026-08-12.parquet' order by event_date")
    assert rows == [
        (1003, 1001, date(2009, 10, 30), "Failure, government assistance provided", True),
        (1002, 1001, date(2026, 7, 15), "Charter discontinued (merger or purchase and assumption)", False),
    ]
