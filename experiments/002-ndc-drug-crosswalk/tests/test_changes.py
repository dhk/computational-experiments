"""Weekly change report: the made-up week from 2026-11-22 to 2026-11-29, item by item."""

import json
from pathlib import Path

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
        "new_products": 0, "new_packages": 1, "obsoleted_products": 0, "obsoleted_packages": 1,
        "returned_products": 1, "changed_products": 0, "changed_packages": 1, "filled_in_products": 0,
        "filled_in_packages": 0, "labelers_renamed": 1,
        "class_changes": 1, "rxnorm_changes": 2, "nadac_rises": 0, "nadac_falls": 1, "nadac_first_prices": 0,
        "nadac_prices_gone": 0, "medicaid_quarters": 1, "condition_links_added": 3,
        "condition_links_removed": 1, "condition_links_renamed": 1}


def test_packages(week):
    (new,) = week["packages"]["new"]
    assert (new["ndc11"], new["ndc_product11"], new["has_page"]) == ("12345067805", "123450678", True)
    (gone,) = week["packages"]["obsoleted"]
    assert (gone["ndc11"], gone["change_type"], gone["from_value"], gone["to_value"]) == \
        ("00999010190", "discontinued", "listed", "absent")
    assert gone["fields"] == []  # an absent package's emptied fields are not "changes"
    (back,) = week["packages"]["changed"]
    assert (back["ndc11"], back["change_type"]) == ("54321009901", "reactivated")
    assert back["has_page"] is False


def test_products_that_return_are_not_new(week):
    p = week["products"]
    assert p["new"] == [] and p["obsoleted"] == []
    (r,) = p["returned"]
    assert r["ndc_product11"] == "543210099"
    assert r["fields"] == [{"field": "directory_status", "from": "excluded_E", "to": "listed"}]


def test_labeler_names_are_current(week):
    assert week["labelers_renamed"] == [
        {"labeler_code": "00999", "from": "SYNTHETIC PHARMA INC", "to": "SYNTHETIC PHARMA HOLDINGS INC"}]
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
