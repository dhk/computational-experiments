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
