"""Weekly change report: the made-up week from 2026-11-22 to 2026-11-29, item by item."""

import json
import shutil
from pathlib import Path

import duckdb

import pytest

from ndcx import changes, site

from test_site import data, export  # noqa: F401  (module fixtures: gold with Medicaid rows, its export)


def load(p: Path):
    return json.loads(p.read_text())


@pytest.fixture(scope="module")
def week(export):
    return load(export / "changes" / "2026-11-29.json")


def test_index_lists_every_week_after_the_first(export):
    index = load(export / "changes" / "index.json")
    assert index["first_snapshot_date"] == "2026-11-22"
    assert [w["snapshot_date"] for w in index["weeks"]] == ["2026-11-29"]
    assert index["weeks"][0]["previous_snapshot_date"] == "2026-11-22"
    assert list(index["weeks"][0]["counts"]) == sorted(changes.COUNT_KEYS)
    assert not (export / "changes" / "2026-11-22.json").exists()
    meta = load(export / "meta.json")
    assert meta["changes"]["latest"] == "2026-11-29" and meta["counts"]["change_weeks"] == 1


def test_counts(week):
    assert week["counts"] == {
        "new_products": 0, "new_packages": 1, "no_longer_listed_products": 0, "no_longer_listed_packages": 1,
        "returned_products": 1, "changed_products": 0, "changed_packages": 1, "filled_in_products": 0,
        "filled_in_packages": 0, "labelers_renamed": 1,
        "class_changes": 1, "rxnorm_changes": 2, "nadac_rises": 0, "nadac_falls": 1, "nadac_first_prices": 0,
        "nadac_prices_gone": 0, "medicaid_quarters": 1, "condition_links_added": 3,
        "condition_links_removed": 1, "condition_links_renamed": 1}


def test_packages(week):
    (new,) = week["packages"]["new"]
    assert (new["ndc11"], new["ndc_product11"], new["has_page"]) == ("12345067805", "123450678", True)
    (gone,) = week["packages"]["no_longer_listed"]
    assert (gone["ndc11"], gone["change_type"], gone["from_value"], gone["to_value"]) == \
        ("00999010190", "discontinued", "listed", "absent")
    assert gone["fields"] == []  # an absent package's emptied fields are not "changes"
    (back,) = week["packages"]["changed"]
    assert (back["ndc11"], back["change_type"]) == ("54321009901", "reactivated")
    assert back["has_page"] is False


def test_products_that_return_are_not_new(week):
    p = week["products"]
    assert p["new"] == [] and p["no_longer_listed"] == []
    (r,) = p["returned"]
    assert r["ndc_product11"] == "543210099"
    assert r["fields"] == [{"field": "directory_status", "from": "excluded_E", "to": "listed"}]


def test_labeler_names_are_current(week):
    assert week["labelers_renamed"] == [
        {"code": "labeler_renamed", "event_id": "2026-11-29:labeler_renamed:00999",
         "labeler_code": "00999", "from": "SYNTHETIC PHARMA INC", "to": "SYNTHETIC PHARMA HOLDINGS INC"}]
    # The product page link carries the labeler's name now, not the one the product last changed under.
    (move,) = week["nadac"]["moves"]
    assert move["labeler_name"] == "SYNTHETIC PHARMA HOLDINGS INC"


def test_nadac(week):
    (move,) = week["nadac"]["moves"]
    assert (move["ndc11"], move["from"], move["to"], move["change_pct"]) == ("00999010130", 0.12345, 0.11, -10.9)
    assert move["title"] == "Examplol tablet" and move["has_page"] is True
    assert week["nadac"]["first_load"] is False


def test_medicaid_quarter_that_arrived(week):
    assert [(q["label"], q["source_snapshot_date"]) for q in week["medicaid_quarters"]] == [("2025 Q4", "2026-11-29")]


def test_condition_links(week):
    c = week["conditions"]
    assert c["first_load"] is False
    assert sorted((a["rxcui"], a["condition_name"]) for a in c["added"]) == [
        ("900021", "Hypertension"), ("900026", "Made-up Syndrome"), ("900026", "Made-up Unlisted")]
    assert [(r["rxcui"], r["condition_name"], r["mesh_descriptor_id"]) for r in c["removed"]] == \
        [("900021", "Stroke", "D900003")]
    assert [(r["from_condition"], r["to_condition"]) for r in c["renamed"]] == [("Pain", "Pain, Acute")]


def test_classes_and_rxnorm(week):
    assert [(c["ndc_product11"], c["change_type"], c["class_name"]) for c in week["classes"]] == \
        [("543210012", "class_added", "Fiction Modulators")]
    assert sorted((r["ndc11"], r["change_type"], r["rxcui"]) for r in week["rxnorm"]) == [
        ("12345067801", "rxcui_added", "900003"), ("12345067801", "rxcui_removed", "900002")]
    # 12345067805 is new this week: its RxNorm link arrives with it and is not listed again.


def test_same_gold_same_files(data, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    site.export_site(data, a)
    site.export_site(data, b)
    for f in sorted((a / "changes").iterdir()):
        assert f.read_bytes() == (b / "changes" / f.name).read_bytes()


def test_summary_matches_the_export(data, export, week):
    gold = data / "gold"
    (w,) = changes.summary(gold)
    assert w["counts"] == week["counts"]
    full = changes.summary(gold, week_ending=w["snapshot_date"])
    assert full["counts"] == week["counts"]
    with pytest.raises(changes.ChangesError):
        changes.summary(gold, week_ending=site.date(2026, 11, 22))


def test_blank_fields_gaining_a_value_are_filled_in_not_changed():
    fill = {"field": "nsde_billing_unit", "from": None, "to": "EA"}
    assert changes.only_filled_in([fill, {"field": "package_description", "from": "", "to": "1 BOTTLE"}])
    assert not changes.only_filled_in([])
    assert not changes.only_filled_in([fill, {"field": "nsde_billing_unit", "from": "EA", "to": "ML"}])
    assert not changes.only_filled_in([{"field": "marketing_end_date", "from": "2026-01-01", "to": None}])


def _items(week):
    for group in ("products", "packages"):
        for rows in week[group].values():
            yield from rows
    yield from week["labelers_renamed"] + week["classes"] + week["rxnorm"] + week["medicaid_quarters"]
    yield from week["nadac"]["moves"] + week["nadac"]["first_prices"] + week["nadac"]["gone"]
    for k in ("added", "removed", "renamed"):
        yield from week["conditions"][k]


def test_every_item_has_a_listed_code_and_a_unique_event_id(export, week):
    index = load(export / "changes" / "index.json")
    items = list(_items(week))
    assert items and all(i["code"] in index["change_codes"] for i in items)
    ids = [i["event_id"] for i in items]
    assert len(ids) == len(set(ids))
    assert all(i.startswith("2026-11-29:") for i in ids)
    # Every count names its unit and the codes it adds up.
    assert set(index["count_definitions"]) == set(changes.COUNT_KEYS)
    for d in index["count_definitions"].values():
        assert d["unit"] and set(d["codes"]) <= set(index["change_codes"])


def test_source_dates_sit_beside_the_week_they_were_seen(week):
    (new,) = week["packages"]["new"]
    assert (new["source_date_field"], new["source_date"]) == ("marketing_start_date", "2026-11-20")
    (gone,) = week["packages"]["no_longer_listed"]
    assert (gone["source_date_field"], gone["source_date"]) == ("marketing_end_date", "2026-11-25")
    (move,) = week["nadac"]["moves"]
    assert (move["source_date_field"], move["source_date"]) == ("nadac_effective_date", move["effective_date"])


def test_sources_header(week):
    by = {s["family"]: s for s in week["sources"]}
    assert by["fda_ndc"]["fetched_in_snapshot"] == "2026-11-29" and by["fda_ndc"]["files"] == ["ndctext.zip"]
    assert by["fda_nsde"]["fetched_in_snapshot"] == "2026-11-22"  # not refetched: still the first week's file
    assert by["rxnorm"]["as_of"] == "2026-11-29"
    assert by["cms_sdud"]["as_of"] == "2025 Q4"
    assert by["medrt"]["as_of_meaning"] == "MED-RT version"


def test_a_first_load_is_a_baseline_not_a_change(data, tmp_path):
    gold = tmp_path / "gold"
    shutil.copytree(data / "gold", gold)
    p = gold / "bridge_ingredient_condition.parquet"
    con = duckdb.connect()
    con.sql(f"""create table b as select * replace (date '2026-11-29' as valid_from, null::date as valid_to)
                from read_parquet('{p}') where valid_to is null""")
    n = con.sql("select count(*) from b").fetchone()[0]
    con.sql(f"copy b to '{p}' (format parquet)")
    w = changes.summary(gold, week_ending=site.date(2026, 11, 29))
    assert w["counts"]["condition_links_added"] == 0
    assert w["baseline"] == {"condition_links": n} and n > 0
    assert w["conditions"]["first_load"] is True and w["conditions"]["added"] == []


def test_a_rebuilt_week_that_differs_is_revised_and_the_old_file_kept(data, tmp_path):
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    site.export_site(data, a)
    first = load(a / "changes" / "2026-11-29.json")
    assert (first["version"], first["revised_at"], first["revisions"]) == (1, None, [])
    # Pretend the earlier build counted one more changed package.
    older = {**first, "counts": {**first["counts"], "changed_packages": 2}}
    (a / "changes" / "2026-11-29.json").write_text(json.dumps(older))
    site.export_site(data, b, previous=a, revision_reason="Fixed the filled-in rule")
    w = load(b / "changes" / "2026-11-29.json")
    assert w["version"] == 2 and w["revised_at"]
    (r,) = w["revisions"]
    assert r["version"] == 1 and r["reason"] == "Fixed the filled-in rule"
    assert r["counts_changed"] == {"changed_packages": [2, 1]}
    assert load(b / r["file"]) == older
    index = load(b / "changes" / "index.json")
    assert (index["weeks"][0]["version"], index["weeks"][0]["revised_at"]) == (2, w["revised_at"])
    # Unchanged on the next rebuild: the history carries over, nothing new is added.
    site.export_site(data, c, previous=b)
    again = load(c / "changes" / "2026-11-29.json")
    assert (again["version"], again["revisions"]) == (2, w["revisions"])
    assert load(c / r["file"]) == older


def _gold_copy(data, tmp_path):
    gold = tmp_path / "gold"
    shutil.copytree(data / "gold", gold)
    return gold


def _rewrite(gold: Path, table: str, sql: str):
    """Replace a gold table with ``sql`` run over it (as ``t``)."""
    p = gold / f"{table}.parquet"
    con = duckdb.connect()
    con.sql(f"create table t as select * from read_parquet('{p}')")
    con.sql(f"create table n as {sql}")
    con.sql(f"copy n to '{p}' (format parquet)")


def test_a_product_that_drops_out_of_both_fda_files_is_no_longer_listed(data, tmp_path):
    gold = _gold_copy(data, tmp_path)
    con = duckdb.connect()
    (p11,) = con.sql(f"""select ndc_product11 from read_parquet('{gold}/dim_product.parquet')
                         where is_current and directory_status = 'listed' and valid_from < date '2026-11-29'
                         order by 1 limit 1""").fetchone()
    # As silver writes it: the listed version closes on 11-29 and nothing follows it.
    _rewrite(gold, "dim_product", f"""select * replace (
                 case when ndc_product11 = '{p11}' and is_current then date '2026-11-29' else valid_to end as valid_to,
                 case when ndc_product11 = '{p11}' and is_current then false else is_current end as is_current) from t""")
    w = changes.summary(gold, week_ending=site.date(2026, 11, 29))
    (gone,) = [p for p in w["products"]["no_longer_listed"] if p["ndc_product11"] == p11]
    assert gone["code"] == "product_no_longer_listed"
    assert gone["fields"] == [{"field": "directory_status", "from": "listed", "to": "absent"}]
    assert w["counts"]["no_longer_listed_products"] == 1


def test_a_condition_link_that_comes_back_after_a_gap_is_added(data, tmp_path):
    gold = _gold_copy(data, tmp_path)
    con = duckdb.connect()
    key = con.sql(f"""select rxcui, relation, mesh_id from read_parquet('{gold}/bridge_ingredient_condition.parquet')
                      where valid_to is null and valid_from = date '2026-11-22' order by 1, 2, 3 limit 1""").fetchone()
    match = f"rxcui = '{key[0]}' and relation = '{key[1]}' and mesh_id = '{key[2]}' and valid_to is null"
    # The link was there until 11-15, gone on 11-22, and back on 11-29.
    _rewrite(gold, "bridge_ingredient_condition", f"""
        select * replace (case when {match} then date '2026-11-29' else valid_from end as valid_from) from t
        union all by name
        select * replace (date '2026-11-08' as valid_from, date '2026-11-15' as valid_to, false as is_current)
        from t where {match}""")
    before = changes.summary(data / "gold", week_ending=site.date(2026, 11, 29))["counts"]["condition_links_added"]
    w = changes.summary(gold, week_ending=site.date(2026, 11, 29))
    assert w["counts"]["condition_links_added"] == before + 1
    assert any((a["rxcui"], a["relation"], a["mesh_id"]) == key for a in w["conditions"]["added"])
    assert not any((r["rxcui"], r["relation"], r["mesh_id"]) == key for r in w["conditions"]["renamed"])


def test_a_snapshot_without_fda_files_still_has_its_week(data, tmp_path):
    gold = _gold_copy(data, tmp_path)
    # A snapshot on 11-25 that only loaded the Medicaid quarter: no FDA files, no package rows.
    _rewrite(gold, "fact_medicaid_utilisation", """select * replace (
                 case when source_snapshot_date = date '2026-11-29' then date '2026-11-25' else source_snapshot_date end
                 as source_snapshot_date) from t""")
    weeks = {w["snapshot_date"]: w for w in changes.summary(gold)}
    assert sorted(weeks) == [site.date(2026, 11, 25), site.date(2026, 11, 29)]
    mid = changes.summary(gold, week_ending=site.date(2026, 11, 25))
    assert [q["label"] for q in mid["medicaid_quarters"]] == ["2025 Q4"]
    assert mid["nadac"]["moves"] == [] and mid["nadac"]["gone"] == []  # no package state of its own
    last = changes.summary(gold, week_ending=site.date(2026, 11, 29))
    assert last["medicaid_quarters"] == []
    assert last["counts"]["nadac_falls"] == 1  # compared with the last package state, 11-22


def test_a_refreshed_medicaid_quarter_does_not_revise_the_week_that_first_loaded_it(data, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    site.export_site(data, a)
    first = load(a / "changes" / "2026-11-29.json")
    assert [q["label"] for q in first["medicaid_quarters"]] == ["2025 Q4"]
    # Gold keeps only the latest load of a quarter; here the 11-29 load no longer shows on 11-29.
    root = tmp_path / "data"
    shutil.copytree(data, root, ignore=shutil.ignore_patterns("site*"))
    _rewrite(root / "gold", "fact_medicaid_utilisation", """select * replace (
                 case when source_snapshot_date = date '2026-11-29' then date '2026-11-22' else source_snapshot_date end
                 as source_snapshot_date) from t""")
    site.export_site(root, b, previous=a)
    w = load(b / "changes" / "2026-11-29.json")
    assert (w["version"], w["revisions"]) == (1, [])
    assert w["medicaid_quarters"] == first["medicaid_quarters"]
    assert w["counts"]["medicaid_quarters"] == 1
