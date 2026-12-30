from datetime import date

from fccasr.render import data as rdata
from fccasr.silver import PERSON_NAME_FIELDS


def test_fact_snapshot_resolves_dimensions_as_of_each_date(q):
    rows = q("""select f.snapshot_date, s.status_code
                from '$root/gold/fact_registration_snapshot.parquet' f
                join '$root/gold/dim_status.parquet' s using (status_sk)
                where f.registration_number = '1000002' order by 1""")
    assert rows == [(date(2026, 11, 22), "G"), (date(2026, 11, 29), "C")]
    assert q("""select count(*) from '$root/gold/fact_registration_snapshot.parquet'
                where owner_sk is null or status_sk is null""") == [(0,)]


def test_changes_between_snapshots(q):
    assert q("""select registration_number, change_type from '$root/gold/fact_registration_change.parquet'
                order by 1, 2""") == [
        ("1000001", "relocate"), ("1000002", "height_change"), ("1000002", "owner_change"),
        ("1000002", "status_change"), ("1000003", "delete"), ("1000004", "insert")]
    assert q("""select height_agl_before, height_agl_after, height_amsl_before, height_amsl_after
                from '$root/gold/fact_registration_change.parquet' where change_type = 'height_change'""") == [
        (61.0, 76.0, 361.0, 376.0)]


def test_dim_owner_carries_no_contact_details(q):
    cols = {r[0] for r in q("select column_name from (describe select * from '$root/gold/dim_owner.parquet')")}
    assert {"phone", "fax", "internet_address", "street_address", "po_box", "first_name"}.isdisjoint(cols)
    assert {"entity_name", "entity_type", "valid_from", "valid_to", "is_current"} <= cols


def test_code_descriptions_are_folded_into_dimensions(q):
    assert ("G", "Granted") in q("select status_code, status from '$root/gold/dim_status.parquet'")
    assert ("I", "Individual") in q("select entity_type_code, entity_type from '$root/gold/dim_owner.parquet'")


def test_dim_date_covers_backfill_and_snapshots(q):
    [(lo, hi)] = q("select min(date), max(date) from '$root/gold/dim_date.parquet'")
    assert lo == date(2010, 1, 4) and hi == date(2026, 11, 29)


def test_dim_structure_one_row_per_registration(q):
    assert q("""select count(*), count(distinct registration_number)
                from '$root/gold/dim_structure.parquet'""") == [(4, 4)]


def test_owner_names_withheld_for_individuals_and_missing_types(q, built):
    rows = dict(q("""select registration_number, entity_name from '$root/gold/dim_owner.parquet'
                     where is_current"""))
    assert rows["1000001"] == "EXAMPLE TOWERS INC"
    assert rows["1000002"] is None  # entity type I
    assert rows["1000004"] is None  # entity type not given
    assert q("""select count(*) from '$root/gold/dim_owner.parquet'
                where (entity_type_code is null or entity_type_code = 'I') and entity_name is not null""") == [(0,)]
    owners = {r["registration_number"]: r["owner"]
              for r in rdata.towers_from_parquet(built / "gold").to_pylist()}
    assert owners == {"1000001": "EXAMPLE TOWERS INC", "1000002": "Name withheld", "1000004": "Name withheld"}


def test_no_person_names_in_any_silver_or_gold_file(q, built):
    files = [f for layer in ("silver", "gold") for f in (built / layer).rglob("*.parquet")]
    checked = set()
    for f in files:  # ULS silver is under uls/, so these are all ASR files
        cols = {r[0] for r in q(f"select column_name from (describe select * from '{f}')")}
        for c in cols & set(PERSON_NAME_FIELDS):
            assert q(f"select count(*) from '{f}' where {c} is not null") == [(0,)], (f, c)
            checked.add(c)
        if {"entity_name", "entity_type_code"} <= cols:
            assert q(f"""select count(*) from '{f}' where entity_name is not null
                         and (entity_type_code is null or entity_type_code = 'I')""") == [(0,)], f
    assert {"first_name", "last_name", "signature_last_name"} <= checked


def test_structures_link_to_their_fcc_record(q, built):
    from fccasr.gold import ASR_RECORD_URL

    assert ASR_RECORD_URL == "https://wireless2.fcc.gov/UlsApp/AsrSearch/asrRegistration.jsp?regKey="
    rows = q("""select unique_system_identifier, asr_record_url from '$root/gold/dim_structure.parquet'""")
    assert rows and all(url == f"{ASR_RECORD_URL}{usi}" for usi, url in rows)
    # the map carries each structure's identifier and the base address, so a withheld owner still links out
    towers = rdata.pack_towers(rdata.towers_from_parquet(built / "gold"), None, "test")
    assert towers["meta"]["asr_record_url"] == ASR_RECORD_URL
    usi = dict(rows)
    assert len(towers["usi"]) == len(towers["reg"]) and all(isinstance(u, int) for u in towers["usi"])
    assert {towers["meta"]["asr_record_url"] + str(u) for u in towers["usi"]} <= {usi[u] for u in towers["usi"]}
