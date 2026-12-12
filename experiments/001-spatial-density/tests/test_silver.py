from datetime import date

import pyarrow.parquet as pq
import pytest

from fccasr.silver import BRONZE_ONLY

CONTACT = set(BRONZE_ONLY["EN"])


def test_coordinates_are_signed_decimal_degrees(q):
    [(lat, lon)] = q("""select latitude, longitude from '$root/silver/reg_co/2026-11-29/data.parquet'
                        where registration_number = '1000001'""")
    assert lat == pytest.approx(38 + 1 / 3600) and lon == -97.0


def test_types_are_parsed(q):
    [(usi, built_on, height)] = q("""select unique_system_identifier, date_constructed, height_of_structure
                                     from '$root/silver/reg_ra/2026-11-22/data.parquet'
                                     where registration_number = '1000001'""")
    assert usi == 101 and built_on == date(2010, 6, 1) and float(height) == 60.0


def test_unparseable_values_go_to_rejects_not_silently_null(q):
    rej = q("select column_name, raw_value from '$root/silver/rejects/2026-11-22/data.parquet'")
    assert rej == [("date_issued", "02/30/2020")]


def test_registration_picks_lowest_array_position(q):
    [(lat, ctype)] = q("""select latitude, coordinate_type from '$root/silver/registration/2026-11-22/data.parquet'
                          where registration_number = '1000002'""")
    assert ctype == "A" and lat == pytest.approx(39 + 30 / 3600)


def test_embedded_break_survives_into_silver(q):
    [(text,)] = q("select remark_text from '$root/silver/reg_re/2026-11-22/data.parquet'")
    assert "\n" in text


def test_owner_history_observed_and_backfilled(q):
    hist = q(f"""select entity_name, valid_from, valid_to, history_source
                 from '$root/silver/owner_history_scd2.parquet'
                 where registration_number = '1000001' order by valid_from""")
    assert hist == [
        ("ORIGINAL OWNER INC", date(2010, 1, 4), date(2015, 3, 1), "backfill_application"),
        ("OLD TOWER LLC", date(2015, 3, 1), date(2026, 11, 22), "backfill_application"),
        ("EXAMPLE TOWERS INC", date(2026, 11, 22), None, "observed"),
    ]  # the dismissed 2016 ownership change is excluded


def test_owner_move_opens_a_version_but_a_contact_change_does_not(q):
    assert q("""select city, is_current from '$root/silver/owner_history_scd2.parquet'
                where registration_number = '1000002' order by valid_from""") == [
        ("EXAMPLEVILLE", False), ("OTHERTOWN", True)]
    # 1000001's phone changed between snapshots; it still has one observed version.
    assert q("""select count(*) from '$root/silver/owner_history_scd2.parquet'
                where registration_number = '1000001' and history_source = 'observed'""") == [(1,)]


def test_owner_history_withholds_names_of_individuals_and_missing_types(q):
    rows = q("""select registration_number, entity_type_code, entity_name, first_name, last_name, city, state
                from '$root/silver/owner_history_scd2.parquet'
                where registration_number in ('1000002', '1000004') order by 1, valid_from""")
    assert rows == [("1000002", "I", None, None, None, "EXAMPLEVILLE", "KS"),
                    ("1000002", "I", None, None, None, "OTHERTOWN", "KS"),
                    ("1000004", None, None, None, None, "EXAMPLEVILLE", "KS")]


def test_contact_details_stay_in_bronze(built):
    bronze = pq.read_schema(built / "bronze" / "reg_en" / "2026-11-29" / "data.parquet")
    assert CONTACT <= set(bronze.names)
    published = list((built / "silver").rglob("*.parquet")) + list((built / "gold").rglob("*.parquet"))
    assert published
    for path in published:
        t = pq.read_table(path)
        if "entity_name" in t.schema.names:  # tables built from EN records
            assert CONTACT.isdisjoint(t.schema.names), path
        values = {v for c in t.columns if str(c.type) == "string" for v in c.to_pylist()}
        assert not {"5550100", "5550199", "5550110", "5550123", "pat@example.invalid",
                    "ops@example.invalid", "1 EXAMPLE WAY", "2 EXAMPLE LANE", "670010001"} & values, path


def test_record_with_too_many_fields_is_kept_out_of_silver(q):
    # only the well-formed owner record is left; its name is withheld because no entity type is given
    assert q("""select entity_type, entity_name from '$root/silver/reg_en/2026-11-29/data.parquet'
                where registration_number = '1000004'""") == [("O", None)]
    assert q("""select source_table, column_name, raw_value from '$root/silver/rejects/2026-11-29/data.parquet'
                where reason like 'too many fields%'""") == [("reg_en", "*", "26")]
    assert q("""select count(*) from '$root/bronze/reg_en/2026-11-29/data.parquet'
                where _extra_fields is not null""") == [(1,)]


def test_status_history(q):
    assert q("""select status_code, valid_from, valid_to from '$root/silver/status_history_scd2.parquet'
                where registration_number = '1000002' order by valid_from""") == [
        ("G", date(2026, 11, 22), date(2026, 11, 29)), ("C", date(2026, 11, 29), None)]
    assert q("""select is_current, valid_to from '$root/silver/status_history_scd2.parquet'
                where registration_number = '1000003'""") == [(False, date(2026, 11, 29))]
