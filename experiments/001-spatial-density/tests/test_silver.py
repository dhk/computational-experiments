from datetime import date

import pyarrow.parquet as pq
import pytest

from fccasr.silver import OWNER, history_path, redact_individual_history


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


def test_owner_contact_change_opens_a_version(q):
    phones = q("""select phone, is_current from '$root/silver/owner_history_scd2.parquet'
                  where registration_number = '1000002' order by valid_from""")
    assert phones == [("5550100", False), ("5550199", True)]


def test_status_history(q):
    assert q("""select status_code, valid_from, valid_to from '$root/silver/status_history_scd2.parquet'
                where registration_number = '1000002' order by valid_from""") == [
        ("G", date(2026, 11, 22), date(2026, 11, 29)), ("C", date(2026, 11, 29), None)]
    assert q("""select is_current, valid_to from '$root/silver/status_history_scd2.parquet'
                where registration_number = '1000003'""") == [(False, date(2026, 11, 29))]


def test_redaction_only_touches_superseded_individual_rows(built):
    h = pq.read_table(history_path(built / "silver", OWNER))
    red = redact_individual_history(h).to_pylist()
    pat = sorted((r for r in red if r["registration_number"] == "1000002"), key=lambda r: r["valid_from"])
    assert pat[0]["phone"] is None and pat[0]["attr_hash"] is None and pat[0]["entity_name"] == "PAT EXAMPLE"
    assert pat[1]["phone"] == "5550199"
    third = [r for r in red if r["registration_number"] == "1000003"][0]  # closed, but an LLC
    assert third["attr_hash"] is not None
