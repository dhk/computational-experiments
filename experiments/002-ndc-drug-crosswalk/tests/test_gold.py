from datetime import date

from ndcx.gold import GOLD_TABLES


def test_every_gold_table_is_written(built):
    for t in GOLD_TABLES:
        assert (built / "gold" / f"{t}.parquet").exists(), t


def test_change_events(q):
    rows = q("select change_type, coalesce(ndc11, ndc_product11, labeler_code), from_value, to_value "
             "from '$root/gold/fact_package_change.parquet' order by 1, 2")
    assert rows == [
        ("class_added", "543210012", None, "Fiction Modulators"),
        ("discontinued", "00999010190", "listed", "absent"),
        ("labeler_renamed", "00999", "SYNTHETIC PHARMA INC", "SYNTHETIC PHARMA HOLDINGS INC"),
        ("new", "12345067805", None, "listed"),
        ("reactivated", "54321009901", "excluded_E", "listed"),
        ("rxcui_added", "12345067801", None, "900003"),
        ("rxcui_added", "12345067805", None, "900002"),
        ("rxcui_removed", "12345067801", "900002", None),
    ]
    assert {r[0] for r in q("select change_date from '$root/gold/fact_package_change.parquet'")} == {date(2026, 11, 29)}


def test_snapshot_fact_uses_the_price_and_labeler_in_effect(q):
    rows = q("""
        select f.snapshot_date, cast(f.nadac_per_unit as varchar), l.labeler_name
        from '$root/gold/fact_package_snapshot.parquet' f
        join '$root/gold/dim_labeler.parquet' l using (labeler_sk)
        where f.ndc11 = '00999010130' order by 1""")
    assert rows == [(date(2026, 11, 22), "0.12345", "SYNTHETIC PHARMA INC"),
                    (date(2026, 11, 29), "0.11000", "SYNTHETIC PHARMA HOLDINGS INC")]


def test_snapshot_fact_has_one_row_per_package_per_snapshot(q):
    assert q("select count(*), count(distinct (snapshot_date, ndc11)) from '$root/gold/fact_package_snapshot.parquet'") == [(15, 15)]


def test_nadac_fact_keeps_each_effective_date_once(q):
    assert q("select ndc11, effective_date, cast(nadac_per_unit as varchar) from '$root/gold/fact_nadac_price.parquet' "
             "where ndc11 = '00999010130' order by 2") == [
        ("00999010130", date(2026, 11, 19), "0.12345"), ("00999010130", date(2026, 11, 26), "0.11000")]


def test_bridges_and_wide_view(q):
    assert q("select hcpcs_code, bill_units, is_current from '$root/gold/bridge_ndc_hcpcs.parquet'") == [("J9990", 10.0, True)]
    wide = q("select ndc11, labeler_name, substances, pharm_classes_epc, rxcuis, hcpcs_codes "
             "from '$root/gold/ndc_wide.parquet' where ndc11 in ('12345067801', '54321001201') order by 1")
    assert wide == [
        ("12345067801", "MADEUP LABS LLC", "ALPHAMADE 325 mg/1; BETAMADE 5 mg/1", "Madeup Analgesic", "900003", None),
        ("54321001201", "FICTION BIO INC", "FICTIMAB 100 mg/mL", "Fiction Inhibitor", None, "J9990"),
    ]


def test_medicaid_fact_and_dimensions(q):
    assert q("select count(*), count(*) filter (where suppressed and units_reimbursed is null) "
             "from '$root/gold/fact_medicaid_utilisation.parquet'") == [(3, 1)]
    assert q("select substance_name from '$root/gold/dim_substance.parquet' order by 1")[0] == ("ALPHAMADE",)
    assert q("select count(*) from '$root/gold/dim_hcpcs.parquet' where hcpcs_code like '9%'") == [(0,)]


def test_every_dimension_that_changes_over_time_is_scd2(q):
    for dim in ("dim_labeler", "dim_product", "dim_package", "dim_rxnorm_concept", "dim_hcpcs",
                "dim_medicaid_rebate"):
        cols = {r[0] for r in q(f"select column_name from (describe select * from '$root/gold/{dim}.parquet')")}
        assert {"valid_from", "valid_to", "is_current"} <= cols, dim


def test_rxnorm_rename_opens_a_new_version_and_absent_asp_closes_nothing(q):
    rows = q("select name, valid_from, valid_to, is_current from '$root/gold/dim_rxnorm_concept.parquet' "
             "where rxcui = '900003' order by valid_from")
    assert [(r[1].isoformat(), r[3]) for r in rows] == [("2026-11-22", False), ("2026-11-29", True)]
    assert rows[1][0].endswith("Extended")
    # The second snapshot has no ASP file, so HCPCS and rebate versions stay open.
    assert q("select count(*) from '$root/gold/dim_hcpcs.parquet' where not is_current") == [(0,)]
    assert q("select count(*) from '$root/gold/dim_medicaid_rebate.parquet' where not is_current") == [(0,)]
