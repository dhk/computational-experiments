from datetime import date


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
        ("1000001", "relocate"), ("1000002", "owner_change"), ("1000002", "status_change"),
        ("1000003", "delete"), ("1000004", "insert")]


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
