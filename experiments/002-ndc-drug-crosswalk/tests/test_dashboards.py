"""dashboards-prep: the small tables the six dashboard demos read (design note 001, section 9)."""

import shutil
from decimal import Decimal

import duckdb
import pytest

from ndcx import dashboards
from ndcx.cli import main


@pytest.fixture
def gold(built, tmp_path):
    """A copy of the sample gold folder, so a test can add rows without touching the shared build."""
    g = tmp_path / "gold"
    shutil.copytree(built / "gold", g)
    return g


def _append(gold, table, sql):
    """Add rows to one gold Parquet file: ``sql`` selects them, with the table's columns in order."""
    path = gold / f"{table}.parquet"
    con = duckdb.connect()
    con.sql(f"create table t as select * from read_parquet('{path}')")
    con.sql(f"insert into t {sql}")
    con.sql(f"copy t to '{path}' (format parquet)")


def _rows(out, name, sql="select * from t"):
    con = duckdb.connect()
    con.sql(f"create view t as select * from read_parquet('{out / (name + '.parquet')}')")
    return con.sql(sql).fetchall()


def test_prep_writes_every_table_and_a_manifest(gold, tmp_path):
    m = dashboards.prep(str(gold), tmp_path / "out")
    assert set(m["tables"]) == set(dashboards.TABLES)
    for name in dashboards.TABLES:
        assert (tmp_path / "out" / f"{name}.parquet").exists()
    assert (tmp_path / "out" / "manifest.json").exists()
    assert m["tables"]["search_package"] == 8


def test_cli_needs_no_data_folder(gold, tmp_path, capsys):
    main(["-q", "dashboards-prep", "--source", str(gold), "--out", str(tmp_path / "cli")])
    assert '"search_package": 8' in capsys.readouterr().out


def test_search_keeps_every_format(gold, tmp_path):
    out = tmp_path / "out"
    dashboards.prep(str(gold), out, ("search_package",))
    rows = _rows(out, "search_package", "select ndc11, ndc11_hyphenated, ndc_as_delivered, delivered_digits from t")
    for ndc11, hyph, delivered, digits in rows:
        assert len(ndc11) == 11 and ndc11.isdigit()
        assert hyph.replace("-", "") == ndc11
        assert "-" not in digits and digits == (delivered or "").replace("-", "")


def test_drill_down_reaches_every_step(gold, tmp_path):
    out = tmp_path / "out"
    dashboards.prep(str(gold), out, ("drill_step",))
    steps = {r[0] for r in _rows(out, "drill_step", "select distinct step_order from t")}
    assert {2, 3, 4, 5, 6} <= steps  # substances, classes, ingredients, RxNorm, HCPCS
    hcpcs = _rows(out, "drill_step", "select key, code, detail from t where step_order = 6")
    assert ("54321001201", "J9990") in {(k, c) for k, c, _ in hcpcs}
    assert all("payment limit" in d for _, _, d in hcpcs)


def test_suppressed_medicaid_cells_are_null_not_zero(gold, tmp_path):
    out = tmp_path / "out"
    dashboards.prep(str(gold), out, ("medicaid_state",))
    by_state = {r[0]: r[1:] for r in _rows(out, "medicaid_state", "select state, status, units from t")}
    assert "XX" not in by_state  # national totals left out
    assert by_state["TX"] == ("suppressed", None)
    assert by_state["CA"][0] == "reported" and by_state["CA"][1] > 0


def test_part_b_converts_only_when_units_match(gold, tmp_path):
    # A NADAC price for the crosswalked package (rebate unit ML), and a second crosswalked package
    # whose rebate unit has no NADAC equivalent.
    _append(gold, "fact_nadac_price",
            "select '54321001201', date '2026-10-08', 2.0, 'ML', 'N', 'N', null, 'B', date '2026-10-08', 'FICTIONAB 10MG/ML'")
    _append(gold, "bridge_ndc_hcpcs",
            "select '00999010130', 'Q9990', '2026Q4', '1 MG', 1.0, 30.0, 30.0, 30.0, date '2026-11-22', null, true")
    _append(gold, "fact_nadac_price",
            "select '00999010130', date '2026-12-01', 0.2, 'ML', 'N', 'N', null, 'G', date '2026-12-01', 'X'")
    out = tmp_path / "out"
    dashboards.prep(str(gold), out, ("partb_vs_nadac",))
    rows = {r[0]: r[1:] for r in _rows(out, "partb_vs_nadac",
                                        "select ndc11, conversion, naive_ratio, converted_ratio from t")}
    conv, naive, converted = rows["54321001201"]
    assert conv == "converted"
    assert naive == pytest.approx(12.345 / 2.0)
    assert converted == pytest.approx(12.345 * 10.0 / (2.0 * 1.0))
    conv, _, converted = rows["00999010130"]
    assert conv.startswith("units differ") and converted is None


def test_part_b_needs_a_usable_package_size(gold, tmp_path):
    _append(gold, "fact_nadac_price",
            "select '54321001201', date '2026-10-08', 2.0, 'ML', 'N', 'N', null, 'B', date '2026-10-08', 'A'")
    con = duckdb.connect()
    path = gold / "dim_medicaid_rebate.parquet"
    con.sql(f"copy (select * replace (case when ndc11 = '54321001201' then 0 else units_per_pkg_size end "
            f"as units_per_pkg_size) from read_parquet('{path}')) to '{path}.tmp' (format parquet)")
    path.with_suffix(".parquet.tmp").replace(path)
    out = tmp_path / "out"
    dashboards.prep(str(gold), out, ("partb_vs_nadac",))
    assert _rows(out, "partb_vs_nadac", "select conversion, converted_ratio from t where ndc11 = '54321001201'") \
        == [("no usable package size", None)]


def test_price_steps_are_marked(gold, tmp_path):
    _append(gold, "fact_nadac_price",
            "select '00999010130', date '2026-12-03', 0.30, 'EA', 'N', 'N', null, 'G', date '2026-12-03', 'X'")
    out = tmp_path / "out"
    dashboards.prep(str(gold), out, ("price_point",))
    rows = _rows(out, "price_point",
                 "select effective_date, nadac_per_unit, is_step from t where ndc11 = '00999010130' order by 1")
    assert [r[2] for r in rows] == [False, False, True]  # first point, -11%, then +173%
    assert rows[-1][1] == Decimal("0.30000")


def test_a_pricing_unit_change_is_not_a_step(gold, tmp_path):
    _append(gold, "fact_nadac_price",
            "select '00999010130', date '2026-12-03', 0.01, 'ML', 'N', 'N', null, 'G', date '2026-12-03', 'X'")
    out = tmp_path / "out"
    dashboards.prep(str(gold), out, ("price_point",))
    last = _rows(out, "price_point", "select pct_change, is_step from t where ndc11 = '00999010130' "
                                     "order by effective_date desc limit 1")
    assert last == [(None, False)]


def test_part_b_ignores_next_quarters_first_rate(gold, tmp_path):
    # The ASP quarter in the sample starts 2026-10-01, so 2027-01-01 belongs to the next quarter.
    _append(gold, "fact_nadac_price",
            "select '54321001201', date '2026-10-08', 2.0, 'ML', 'N', 'N', null, 'B', date '2026-10-08', 'A'")
    _append(gold, "fact_nadac_price",
            "select '54321001201', date '2027-01-01', 9.0, 'ML', 'N', 'N', null, 'B', date '2027-01-01', 'A'")
    out = tmp_path / "out"
    dashboards.prep(str(gold), out, ("partb_vs_nadac",))
    assert _rows(out, "partb_vs_nadac", "select nadac_per_unit from t where ndc11 = '54321001201'") == [(Decimal("2.00000"),)]


def test_price_window_keeps_a_seed_rate(gold, tmp_path, monkeypatch):
    # Move the window's start past the sample's first rates: the last earlier rate stays as a seed.
    monkeypatch.setitem(dashboards.TABLES, "price_point",
                        dashboards.TABLES["price_point"].replace(dashboards.PRICE_FROM, "2026-11-25"))
    out = tmp_path / "out"
    dashboards.prep(str(gold), out, ("price_point",))
    rows = _rows(out, "price_point", "select effective_date, previous_per_unit from t "
                                     "where ndc11 = '00999010130' order by effective_date")
    assert [str(r[0]) for r in rows] == ["2026-11-19", "2026-11-26"]  # seed, then the in-window rate
    assert rows[1][1] is not None  # compared with the seed


def test_orphans_list_cms_ndcs_fda_does_not_know(gold, tmp_path):
    _append(gold, "fact_nadac_price",
            "select '99999999999', date '2026-10-08', 1.0, 'EA', 'N', 'N', null, 'G', date '2026-10-08', 'GHOST'")
    out = tmp_path / "out"
    dashboards.prep(str(gold), out, ("orphan_ndc",))
    assert _rows(out, "orphan_ndc", "select source, ndc11, source_name from t") == [("NADAC", "99999999999", "GHOST")]


SEARCH_ROWS = """
 ('00002143380','00002-1433-80','0002-1433-80','0002143380','4-4-2','000021433','Trulicity','dulaglutide','000002143380'),
 ('00000143380','00000-1433-80','00000-1433-80','0000143380','5-4-2','000001433','Ghost','ghost','000000143380'),
 ('12345067801','12345-0678-01','12345-678-01','1234567801','5-3-2','123450678','Vitamin B12','cyanocobalamin','012345067801'),
 ('99999000101','99999-0001-01','99999-0001-01','99999000101','5-4-2','999990001','Humulin 70/30','insulin','099999000101')"""


@pytest.mark.parametrize("typed, want", [
    ("0002-1433-80", ["00002143380"]),      # 4-4-2 as FDA delivers it
    ("00002143380", ["00002143380"]),       # 11-digit billing format
    ("000002-1433-80", ["00002143380"]),    # 12-digit 6-4-2 must not also pad into 00000143380
    ("000002143380", ["00002143380"]),
    ("0002143380", ["00002143380"]),        # 10 digits: matched only as FDA spelled it
    ("0002-1433", ["00002143380"]),         # product NDC
    ("12345-678-01", ["12345067801"]),      # 5-3-2
    ("Vitamin B12", ["12345067801"]),       # a name with digits is still a name
    ("Humulin 70/30", ["99999000101"]),
    ("", []),
])
def test_drill_down_search_on_every_format(typed, want):
    import re
    from pathlib import Path
    page = Path(__file__).parents[1] / "dashboards" / "evidence" / "pages" / "drill-down.md"
    sql = re.search(r"```sql matches\n(.*?)```", page.read_text(), re.S).group(1)
    con = duckdb.connect()
    con.sql("create schema ndc")
    con.sql(f"""create table ndc.search_package as select *, 'Labeler' as labeler_name, 'listed' as directory_status
                from (values {SEARCH_ROWS}) t(ndc11, ndc11_hyphenated, ndc_as_delivered, delivered_digits,
                ndc_layout, ndc_product11, proprietary_name, nonproprietary_name, ndc12)""")
    got = [r[0] for r in con.sql(sql.replace("${inputs.ndc}", typed.replace("'", "''"))).fetchall()]
    assert got == want


def test_price_weeks_reach_the_newest_rate_and_carry_old_ones():
    import re
    from pathlib import Path
    page = Path(__file__).parents[1] / "dashboards" / "evidence" / "pages" / "price-by-class.md"
    sql = re.search(r"```sql weekly\n(.*?)```", page.read_text(), re.S).group(1)
    con = duckdb.connect()
    con.sql("create schema ndc")
    con.sql("""create table ndc.price_point as select * from (values
        ('A', '1', 'Generic', 'EA', date '2026-10-01', 1.0),   -- a Thursday: shows from the next Monday
        ('B', '2', 'Generic', 'EA', date '2022-06-01', 2.0),   -- only a seed rate, carried forward
        ('C', '3', 'Brand', 'EA', date '2026-12-10', 3.0)      -- the newest rate in the release
        ) t(class_name, ndc11, brand_generic, pricing_unit, effective_date, nadac_per_unit)""")
    weeks = {cls: con.sql(sql.replace("${inputs.cls.value}", cls)).fetchall() for cls in "ABC"}
    assert all(weeks[c] for c in "ABC")
    assert str(weeks["A"][0][0]) == "2026-10-05"
    assert str(weeks["B"][0][0]) == "2023-01-02" and str(weeks["B"][-1][0]) == "2026-12-14"
    assert str(weeks["C"][-1][0]) == "2026-12-14"
