from datetime import date

import pyarrow as pa
import pyarrow.parquet as pq

from ndcx import scd2


def test_rejects_carry_reasons_and_never_show_cpt_codes(q):
    rows = q("select source_table, reason, value from '$root/silver/rejects/2026-11-22/data.parquet' order by 1, 2")
    reasons = {(t, r) for t, r, _ in rows}
    assert ("fda_ndc_package", "ndc_ambiguous_10_digit") in reasons
    assert ("fda_nsde", "nsde_ndc11_disagrees") in reasons
    assert ("cms_nadac", "ndc_not_numeric") in reasons
    assert ("cms_sdud", "duplicate_key") in reasons
    assert ("rxnorm_rxnsat", "ndc_not_11_digits") in reasons
    assert ("fda_ndc_product", "bad_date") in reasons
    cpt = [v for t, r, v in rows if r == "cpt_withheld"]
    assert len(cpt) == 2 and cpt == [None, None]


def test_earlier_nsde_partition_is_reused_without_repeating_its_rejects(q, built):
    assert q("select count(*) from '$root/silver/rejects/2026-11-29/data.parquet' where source_table = 'fda_nsde'") == [(0,)]
    assert q("select count(*) from '$root/silver/package_status/2026-11-29/data.parquet' "
             "where nsde_billing_unit is not null") == [(5,)]


def test_package_normalisation_keeps_layout_and_delivered_value(q):
    rows = q("select ndc11, ndc_as_delivered, ndc_layout, ndc12 from '$root/silver/package/2026-11-22/data.parquet' "
             "order by 1")
    assert ("00999010130", "0999-0101-30", "4-4-2", "000999010130") in rows
    assert ("12345067801", "12345-678-01", "5-3-2", "012345067801") in rows
    assert ("54321001201", "54321-0012-1", "5-4-1", "054321001201") in rows


def test_multi_valued_fields_are_split(q):
    subs = q("select substance_name, strength, strength_unit from '$root/silver/product_substance/2026-11-22/data.parquet' "
             "where ndc_product11 = '123450678' order by ordinal")
    assert subs == [("ALPHAMADE", "325", "mg/1"), ("BETAMADE", "5", "mg/1")]
    classes = q("select class_name, class_type from '$root/silver/product_pharm_class/2026-11-22/data.parquet' "
                "where ndc_product11 = '009990101' order by 2")
    assert classes == [("Example Blocker", "EPC"), ("Example Receptor Antagonists", "MoA")]
    routes = q("select route_name from '$root/silver/product_route/2026-11-22/data.parquet' "
               "where ndc_product11 = '543210012' order by 1")
    assert routes == [("INTRAVENOUS",), ("SUBCUTANEOUS",)]


def test_excluded_products_and_nsde_only_packages_get_a_status(q):
    rows = dict(q("select ndc11, directory_status from '$root/silver/package_status/2026-11-22/data.parquet'"))
    assert rows["54321009901"] == "excluded_E"
    assert rows["00999020010"] == "absent"
    assert rows["00999010130"] == "listed"


def test_nadac_restores_lost_leading_zeros_and_types_values(q):
    rows = q("select ndc11, ndc_zero_padded, cast(nadac_per_unit as varchar), effective_date "
             "from '$root/silver/nadac/2026-11-22/data.parquet' order by 1")
    assert ("00999010190", True, "0.10000", date(2026, 11, 19)) in rows
    assert ("00999010130", False, "0.12345", date(2026, 11, 19)) in rows


def test_asp_keeps_level_ii_only_with_the_quarter_from_the_file_name(q):
    assert q("select hcpcs_code, effective_quarter, cast(payment_limit as varchar) "
             "from '$root/silver/asp_payment_limit/2026-11-22/data.parquet' order by 1") == [
        ("J9990", "2026Q4", "12.345"), ("Q9990", "2026Q4", "0.250")]
    assert q("select ndc11, hcpcs_code, bill_units from '$root/silver/asp_ndc_hcpcs/2026-11-22/data.parquet'") == [
        ("54321001201", "J9990", 10.0)]


def test_mdrp_keeps_latest_quarter_per_ndc(q):
    assert q("select ndc11, quarter, cod_status from '$root/silver/mdrp_product/2026-11-22/data.parquet' order by 1") == [
        ("00999010130", 3, "03"), ("54321001201", 3, "07")]


def test_sdud_keeps_suppressed_cells_null_and_rebuilds_ndc_from_segments(q):
    rows = q("select state, suppressed, units_reimbursed, number_of_prescriptions, is_national_total, quarter_start_date "
             "from '$root/silver/sdud/2026-11-22/data.parquet' where ndc11 = '00999010130' order by state")
    assert rows == [("CA", False, 1200.5, 40, False, date(2025, 10, 1)),
                    ("TX", True, None, None, False, date(2025, 10, 1)),
                    ("XX", False, 5000.0, 180, True, date(2025, 10, 1))]


def test_histories_record_changes_and_skip_absent_sources(built):
    lab = pq.read_table(built / "silver" / "labeler_history.parquet").to_pylist()
    names = sorted((r["labeler_name"], r["valid_from"], r["valid_to"]) for r in lab if r["labeler_code"] == "00999")
    assert names == [("SYNTHETIC PHARMA HOLDINGS INC", date(2026, 11, 29), None),
                     ("SYNTHETIC PHARMA INC", date(2026, 11, 22), date(2026, 11, 29))]
    # ASP and MDRP were absent from the second snapshot: their histories stay open.
    for name in ("ndc_hcpcs", "mdrp"):
        h = pq.read_table(built / "silver" / f"{name}_history.parquet")
        assert all(h.column("is_current").to_pylist()), name
        assert scd2.merged_snapshots(h) == ["2026-11-22"]


def test_no_cpt_value_reaches_any_public_table(built):
    import duckdb
    files = [p for layer in ("silver", "gold") for p in (built / layer).rglob("*.parquet")]
    assert files
    for f in files:
        t = pq.read_table(f)
        for name in t.schema.names:
            if str(t.schema.field(name).type) == "string":
                vals = duckdb.sql(f"select count(*) from t where \"{name}\" in ('90999', 'A CPT-coded line')").fetchall()
                assert vals == [(0,)], (f, name)


def test_only_rxnorms_own_rows_reach_silver_and_gold(q, built):
    for f in list((built / "silver").rglob("*.parquet")) + list((built / "gold").rglob("*.parquet")):
        names = [r[0] for r in q(f"select column_name from (describe select * from '{f}')")]
        if "sab" in names:
            assert q(f"select count(*) from '{f}' where sab <> 'RXNORM'") == [(0,)], f
        hits = q(f"select count(*) from (select * from '{f}') t where t::varchar like '%88888888888%' "
                 f"or t::varchar like '%SPL-ONLY NAME%'")
        assert hits == [(0,)], f


def test_mdrp_dates_with_a_time_parse(q):
    assert q("select reactivation_date::varchar from '$root/silver/mdrp_product/2026-11-22/data.parquet' "
             "where ndc11 = '54321001201'") == [("2015-03-04",)]
    assert q("select count(*) from '$root/silver/rejects/2026-11-22/data.parquet' "
             "where source_table = 'cms_mdrp_product' and reason = 'bad_date'") == [(0,)]


def _pick_labelers(products, snapshot=date(2026, 12, 14)):
    import duckdb

    from ndcx.silver import labeler_sql
    con = duckdb.connect()
    t = pa.table({"labeler_code": [p[0] for p in products], "labeler_name": [p[1] for p in products]})
    con.register("s_product", t)
    return {r[0]: (r[1], r[2]) for r in con.sql(labeler_sql(snapshot)).fetchall()}


def test_labeler_name_pick_is_the_same_whatever_the_row_order():
    rows_ = [("32228", "Celltrion, Inc."), ("32228", "CELLTRION, INC."),
             ("11111", "Acme Labs"), ("11111", "Zeta Labs"),        # tie on count and length
             ("22222", "Beta Inc"), ("22222", "BETA  INC"), ("22222", "Gamma Pharma")]
    picks = {_pick_labelers(r)["32228"] for r in (rows_, rows_[::-1])}
    assert len(picks) == 1
    for perm in (rows_, rows_[::-1], rows_[2:] + rows_[:2]):
        got = _pick_labelers(perm)
        assert got["11111"] == ("Acme Labs", 2)
        # Beta Inc in two spellings outnumbers Gamma Pharma once case and spacing are ignored.
        assert got["22222"][0] in ("Beta Inc", "BETA  INC") and got["22222"][1] == 3
        assert got == _pick_labelers(rows_)
