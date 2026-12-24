"""Site export (brief 003): made-up Medicaid rows covering every cell state the site has to draw."""

import json
import shutil
from datetime import date
from pathlib import Path

import duckdb
import pytest

from ndcx import site

# product 009990101 has packages 00999010130 and 00999010190 in the sample gold.
P30, P90 = "00999010130", "00999010190"
MEDICAID = [
    # ndc11, state, national, year, quarter, type, suppressed, prescriptions
    (P30, "CA", False, 2025, 3, "FFSU", False, 60),
    (P90, "CA", False, 2025, 3, "MCOU", False, 40),
    (P30, "CA", False, 2025, 4, "FFSU", False, 110),
    (P30, "TX", False, 2025, 3, "FFSU", False, 50),
    (P30, "TX", False, 2025, 3, "MCOU", True, None),
    (P30, "TX", False, 2025, 4, "FFSU", False, 70),
    (P30, "NY", False, 2025, 3, "FFSU", True, None),
    (P90, "NY", False, 2025, 3, "MCOU", True, None),
    (P30, "NY", False, 2025, 4, "FFSU", False, 20),
    (P30, "FL", False, 2025, 4, "FFSU", False, 30),
    (P30, "WA", False, 2025, 3, "FFSU", False, 0),
    (P30, "WA", False, 2025, 4, "FFSU", False, 15),
    (P30, "XX", True, 2025, 3, "FFSU", False, 9999),
    (P30, "XX", True, 2025, 4, "FFSU", False, 9999),
    # 2024 Q1 is older than the four quarters shown and must be ignored
    (P30, "CA", False, 2024, 1, "FFSU", False, 1),
    (P30, "CA", False, 2024, 2, "FFSU", False, 1),
    (P30, "CA", False, 2024, 3, "FFSU", False, 1),
]


@pytest.fixture(scope="module")
def data(built, tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("site") / "data"
    shutil.copytree(built / "gold", root / "gold")
    con = duckdb.connect()
    con.sql("""create table m (ndc11 varchar, state varchar, is_national_total boolean, year integer,
               quarter integer, utilization_type varchar, suppressed boolean, number_of_prescriptions bigint,
               source_snapshot_date date)""")
    # 2025 Q4 arrived with the second snapshot; everything else was already there with the first.
    con.executemany("insert into m values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [(*r, date(2026, 11, 29) if (r[3], r[4]) == (2025, 4) else date(2026, 11, 22)) for r in MEDICAID])
    con.sql(f"copy m to '{root / 'gold' / 'fact_medicaid_utilisation.parquet'}' (format parquet)")
    # The load history to match: every quarter loaded once, in the snapshot above.
    con.sql(f"""copy (select source_snapshot_date as snapshot_date, year, quarter,
                             make_date(year, quarter * 3 - 2, 1) as quarter_start_date, count(*) as row_count,
                             md5(string_agg(ndc11 || state || utilization_type, '' order by all)) as content_hash,
                             'initial' as load_type, null::date as previous_load_snapshot_date,
                             'sdud_' || year || '.csv' as source_files, null::varchar as source_sha256
                      from m group by all)
                to '{root / 'gold' / 'fact_medicaid_load.parquet'}' (format parquet)""")
    return root


@pytest.fixture(scope="module")
def export(data) -> Path:
    out = data / "site" / "out"
    site.export_site(data, out)
    return out


def load(p: Path):
    return json.loads(p.read_text())


def _find(rows, state, year, quarter):
    return next(r for r in rows if r["state_code"] == state and (r["year"], r["quarter"]) == (year, quarter))


def cell(product, state, quarter, year=2025):
    return _find(product["states"]["rows"], state, year, quarter)


def change(product, state, quarter, year=2025):
    return _find(product["states"]["changes"], state, year, quarter)


def test_meta(export):
    m = load(export / "meta.json")
    assert m["snapshot_date"] == "2026-11-29"
    assert m["license"] == "CC BY 4.0"
    assert m["medicaid_quarters"] == ["2024 Q2", "2024 Q3", "2025 Q3", "2025 Q4"]
    assert m["counts"]["product_pages"] == 2
    assert {s["state_code"] for s in m["states"]} >= {"CA", "DC", "PR"}


def test_pages_only_for_products_with_price_or_medicaid(export):
    assert sorted(p.name for p in (export / "products").iterdir()) == ["009990101.json", "123450678.json"]


def test_state_statuses(export):
    p = load(export / "products" / "009990101.json")
    assert cell(p, "CA", 3) == {**cell(p, "CA", 3), "prescriptions": 100, "status": "reported"}
    assert cell(p, "TX", 3)["status"] == "partial" and cell(p, "TX", 3)["prescriptions"] == 50
    assert cell(p, "NY", 3)["status"] == "hidden" and cell(p, "NY", 3)["prescriptions"] is None
    assert cell(p, "FL", 3)["status"] == "no_row" and cell(p, "FL", 3)["prescriptions"] is None
    assert cell(p, "CA", 3)["state"] == "California"
    assert "XX" not in {r["state_code"] for r in p["states"]["rows"]}


def test_changes_only_when_both_quarters_complete(export):
    p = load(export / "products" / "009990101.json")
    assert change(p, "CA", 4) == {**change(p, "CA", 4), "change_pct": 10.0, "status": "computed"}
    for state in ("TX", "NY", "FL", "WA"):  # partial, hidden, no row, zero base
        assert change(p, state, 4)["status"] == "not_computable"
        assert change(p, state, 4)["change_pct"] is None
    # 2024 Q3 to 2025 Q3 is not the quarter before, even though they sit side by side
    assert change(p, "CA", 3)["status"] == "not_computable"
    assert change(p, "CA", 3, year=2024)["status"] == "computed"


def test_no_hidden_or_missing_value_is_zero(export):
    for f in (export / "products").iterdir():
        for r in load(f)["states"]["rows"]:
            if r["status"] in ("hidden", "no_row"):
                assert r["prescriptions"] is None, r
            else:
                assert isinstance(r["prescriptions"], int), r


def test_price_only_product_has_empty_states_and_no_part_b(export):
    p = load(export / "products" / "123450678.json")
    assert p["states"]["rows"] == [] and p["states"]["changes"] == []
    assert p["part_b"]["status"] == "not_published"
    assert [k["nadac"]["status"] for k in p["packages"]] == ["reported", "no_nadac"]


def test_search_covers_every_package(export, data):
    rows = [r for f in (export / "search" / "ndc").iterdir() for r in load(f)]
    con = duckdb.connect()
    n = con.sql(f"select count(*) from '{data / 'gold' / 'ndc_wide.parquet'}'").fetchone()[0]
    assert len(rows) == n
    by = {r[0]: r for r in rows}
    assert by[P30][1:3] == ["009990101", "Examplol tablet"] and by[P30][5] is True
    assert by["54321001201"][5] is False
    assert by["00999020010"][1] is None


def test_name_search(export):
    rows = load(export / "search" / "names" / "ex.json")
    assert {r[1] for r in rows} == {"009990101"}


def test_no_cpt_codes(export):
    # schema.json only carries the descriptions that say CPT codes are withheld.
    text = "".join(f.read_text() for f in export.rglob("*.json") if f.name != "schema.json")
    assert "cpt" not in text.lower()


def test_deterministic(data, export, tmp_path):
    again = tmp_path / "again"
    site.export_site(data, again)
    for f in export.rglob("*.json"):
        assert (again / f.relative_to(export)).read_text() == f.read_text(), f


def test_refuses_wrong_snapshot(data, tmp_path):
    with pytest.raises(site.SiteExportError, match="2026-11-29"):
        site.export_site(data, tmp_path / "x", snapshot=date(2026, 12, 5))


def test_refuses_to_replace_other_folders(data, tmp_path):
    (tmp_path / "keep.txt").write_text("mine")
    with pytest.raises(site.SiteExportError, match="not a site export"):
        site.export_site(data, tmp_path)
    assert (tmp_path / "keep.txt").exists()


def test_schema_document(export):
    doc = load(export / "schema.json")
    names = {t["name"] for t in doc["tables"]}
    assert {"ndc_wide", "fact_medicaid_utilisation", "fact_nadac_price"} <= names
    assert all(f["description"] for t in doc["tables"] for f in t["fields"])
    assert doc["datasets"] == {"gold": "ndc", "silver": "ndc_silver"}
    assert "ndc_bronze" not in json.dumps(doc)
    assert any(v["name"] == "dim_package_current" for v in doc["views"])


# Page dates: a page keeps its date while its data stays the same (audit item 4).

def _products(out: Path) -> dict[str, dict]:
    return {f.stem: load(f) for f in sorted((out / "products").glob("*.json"))}


def _as_older_export(src: Path, dst: Path, snapshot: str, last_changed: str | None, old_format=False) -> None:
    """Copy an export and make it look like an earlier week's."""
    shutil.copytree(src, dst)
    meta = load(dst / "meta.json")
    meta["snapshot_date"] = snapshot
    (dst / "meta.json").write_text(json.dumps(meta))
    for f in (dst / "products").glob("*.json"):
        d = load(f)
        d["snapshot_date"] = snapshot
        if old_format:
            d.pop("content_hash"), d.pop("last_changed")
        else:
            d["last_changed"] = last_changed
        f.write_text(json.dumps(d))


def test_first_export_dates_every_page_to_its_snapshot(export):
    for p in _products(export).values():
        assert p["last_changed"] == "2026-11-29"
        assert len(p["content_hash"]) == 64
        assert p["content_hash"] == site.content_hash(p)
    m = load(export / "meta.json")
    assert m["counts"]["product_pages_changed"] == m["counts"]["product_pages"]
    assert m["page_dates"]["previous_export_snapshot"] is None


def test_unchanged_page_keeps_its_date_and_a_changed_one_gets_the_snapshot(data, export, tmp_path):
    prev = tmp_path / "prev"
    _as_older_export(export, prev, "2026-11-22", "2026-11-08")
    edited = min((prev / "products").glob("*.json"))
    d = load(edited)
    d["title"] = "A title from an earlier week"
    d.pop("content_hash")  # worked out from the file when missing
    edited.write_text(json.dumps(d))

    out = tmp_path / "out"
    site.export_site(data, out, previous=prev)
    got = _products(out)
    assert got[edited.stem]["last_changed"] == "2026-11-29"
    others = [p for k, p in got.items() if k != edited.stem]
    assert others and all(p["last_changed"] == "2026-11-08" for p in others)
    m = load(out / "meta.json")
    assert m["counts"]["product_pages_changed"] == 1
    assert m["page_dates"]["previous_export_snapshot"] == "2026-11-22"


def test_export_from_before_page_dates_counts_as_last_seen_on_its_snapshot(data, export, tmp_path):
    prev = tmp_path / "prev"
    _as_older_export(export, prev, "2026-11-22", None, old_format=True)
    out = tmp_path / "out"
    site.export_site(data, out, previous=prev)
    assert {p["last_changed"] for p in _products(out).values()} == {"2026-11-22"}


def test_rebuilding_a_snapshot_keeps_its_dates(data, export, tmp_path):
    prev = tmp_path / "prev"
    _as_older_export(export, prev, "2026-11-22", "2026-11-15")
    out = tmp_path / "out"
    site.export_site(data, out, previous=prev)
    site.export_site(data, out)  # default previous: out itself
    assert {p["last_changed"] for p in _products(out).values()} == {"2026-11-15"}


def test_a_later_export_carries_no_dates_back(data, export, tmp_path):
    prev = tmp_path / "prev"
    _as_older_export(export, prev, "2026-12-06", "2026-12-06")
    out = tmp_path / "out"
    site.export_site(data, out, previous=prev)
    assert {p["last_changed"] for p in _products(out).values()} == {"2026-11-29"}


def test_page_dates_ignore_the_snapshot_licence_and_format(export):
    p = next(iter(_products(export).values()))
    same = {**p, "snapshot_date": "2030-01-01", "license": "x", "credit": "y", "format_version": 9}
    assert site.content_hash(same) == p["content_hash"]
    assert site.content_hash({**p, "title": "different"}) != p["content_hash"]
