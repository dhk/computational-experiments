"""The weekly change report the site export writes into changes/ (src/fccasr/site_changes.py)."""

import csv
import json
from datetime import date
from pathlib import Path

import pytest

from fccasr import delta, site_changes, site_export
from fccasr import pipeline as asr_pipeline
from fccasr import sample as asr_sample
from fccasr.uls import pipeline, sample

WEEK = "2026-11-29"


@pytest.fixture(scope="module")
def root(tmp_path_factory) -> Path:
    r = tmp_path_factory.mktemp("changes") / "data"
    asr_sample.write_sample(r / "raw")
    asr_pipeline.rebuild(r)
    sample.write_sample(pipeline.paths(r)["raw"])
    pipeline.rebuild(r)
    return r


@pytest.fixture(scope="module")
def out(root, tmp_path_factory) -> Path:
    o = tmp_path_factory.mktemp("export")
    site_export.export(root / "gold", o, uls_gold=root / "uls" / "gold", gate="linked")
    return o


def _read(p: Path):
    return json.loads(p.read_text())


def _csv(p: Path) -> list[dict]:
    with open(p) as fh:
        return list(csv.DictReader(fh))


def test_index_lists_each_week_newest_first_with_its_files(out):
    idx = _read(out / "changes" / "index.json")
    assert [w["snapshot_date"] for w in idx["weeks"]] == [WEEK]
    assert _read(out / "meta.json")["counts"]["change_weeks"] == 1
    for f in (f"{WEEK}.json", f"{WEEK}/structures.csv", f"{WEEK}/licences.csv"):
        assert (out / "changes" / f).exists(), f


def test_counts_match_the_gold_change_facts(root, out):
    """The report recomputes nothing: its counts are `fccasr delta`'s, from the same tables."""
    w = _read(out / "changes" / f"{WEEK}.json")
    d = delta.summary(root, date.fromisoformat(WEEK))
    assert {k: v for k, v in w["structures"]["counts"].items() if v} == d["asr"]
    by = {e: {t: n for t, n in v.items() if n} for e, v in w["licences"]["by_entity"].items()}
    assert {e: v for e, v in by.items() if v} == d["uls"]["by_entity"]
    assert {f"{m['from']}>{m['to']}": m["licences"] for m in w["licences"]["licence_status_moves"]} == d["uls"]["licence_status_moves"]
    assert len(_csv(out / "changes" / WEEK / "structures.csv")) == w["structures"]["rows_total"] == sum(d["asr"].values())
    assert len(_csv(out / "changes" / WEEK / "licences.csv")) == w["licences"]["rows_total"]


def test_prose_answers_first_and_names_both_sources(out):
    w = _read(out / "changes" / f"{WEEK}.json")
    assert w["title"] == "What changed in the week to November 29, 2026"
    assert w["summary"][0].startswith("Between the FCC Antenna Structure Registration snapshots of 2026-11-22 and 2026-11-29")
    assert any(s.startswith("Between the FCC Universal Licensing System snapshots") for s in w["summary"])
    assert "Active (A) to Cancelled (C): 1 licence" in " ".join(w["summary"])


def test_owner_names_only_where_gold_publishes_them_and_no_licensee_names(out):
    w = _read(out / "changes" / f"{WEEK}.json")
    owners = {o for r in w["structures"]["rows"] for o in (r["owner_before"], r["owner_after"])}
    assert "Name withheld" in owners, "the sample's individual owner stays withheld"
    text = (out / "changes" / f"{WEEK}.json").read_text() + (out / "changes" / WEEK / "licences.csv").read_text()
    assert "licensee" not in text.lower()
    assert "licensee_name" not in site_changes.LICENCE_CSV_COLUMNS


def test_rows_link_a_page_only_when_the_structure_has_one(out):
    pages = {p.stem for p in (out / "structures").glob("*.json")}
    for r in _csv(out / "changes" / WEEK / "structures.csv"):
        assert (r["has_page"] == "true") == (r["registration_number"] in pages)
        assert bool(r["page_url"]) == (r["registration_number"] in pages)


def test_a_source_without_two_snapshots_is_not_compared(root, tmp_path):
    """Licences pinned to the first week: the week to 11-29 compares structures only."""
    site_export.export(root / "gold", tmp_path, uls_gold=root / "uls" / "gold", gate="linked",
                       uls_snapshot_date=date(2026, 11, 22))
    w = _read(tmp_path / "changes" / f"{WEEK}.json")
    assert "licences" not in w and w["headline"]["licence_records_changed"] is None
    assert not (tmp_path / "changes" / WEEK / "licences.csv").exists()
    assert any("Universal Licensing System was not compared" in s for s in w["summary"])


def _week(n_insert: int, cancelled: int = 0) -> dict:
    return {"structures": {"counts": {**{t: 0 for t in site_changes.STRUCTURE_CHANGE_TYPES}, "insert": n_insert}},
            "licences": {"by_entity": {"licence": {"insert": 0, "delete": 0, "update": cancelled}},
                         "licence_status_moves": [{"from": "A", "from_label": "Active (A)", "to": "C",
                                                   "to_label": "Cancelled (C)", "licences": cancelled}] if cancelled else []}}


def test_notable_shifts_compare_with_the_recent_average():
    earlier = [_week(30, 40), _week(34, 44), _week(26, 36)]
    got = site_changes._notable(_week(31, 223), earlier)
    assert sorted(n["measure"] for n in got) == ["licences.licence.update", "licences.status.A>C"]
    top = next(n for n in got if n["measure"] == "licences.status.A>C")
    assert top["this_week"] == 223 and top["recent_average"] == 40.0 and top["weeks_compared"] == 3
    assert top["text"] == ("Licences moving from Active (A) to Cancelled (C): 223, 5.6 times the average of the "
                           "previous 3 weeks (40).")


def test_notable_ignores_small_counts_and_weeks_that_did_not_compare_the_source():
    assert site_changes._notable(_week(12), [_week(3), _week(4)]) == []  # under 20 either way
    no_uls = {"structures": _week(30)["structures"]}
    got = site_changes._notable(_week(30, 223), [no_uls, no_uls])
    assert [n for n in got if n["measure"].startswith("licences")] == []
    assert site_changes._notable(_week(30), []) == []


def test_a_long_week_keeps_its_full_count_when_the_json_list_is_cut(root, tmp_path, monkeypatch):
    monkeypatch.setattr(site_changes, "STRUCTURE_ROWS_IN_JSON", 2)
    site_export.export(root / "gold", tmp_path, uls_gold=root / "uls" / "gold", gate="linked")
    w = _read(tmp_path / "changes" / f"{WEEK}.json")
    assert len(w["structures"]["rows"]) == 2
    assert w["structures"]["rows_total"] == w["headline"]["structure_changes"] == 6
    assert len(_csv(tmp_path / "changes" / WEEK / "structures.csv")) == 6


def _uls_gold(tmp_path: Path) -> Path:
    """A licence whose service changes on 12-06 and whose call sign changes in the week to 11-29."""
    import duckdb
    g = tmp_path / "uls" / "gold"
    g.mkdir(parents=True)
    con = duckdb.connect()
    con.sql(f"""copy (select * from (values
            (7, 'Microwave', 'MG', date '2026-11-22'), (7, 'Microwave', 'CF', date '2026-12-06'),
            (8, 'Microwave', 'MG', date '2026-11-15'), (8, 'Microwave', null, date '2026-11-22'))
            t(unique_system_identifier, service_group, radio_service_code, valid_from))
        to '{g / 'uls_dim_licence.parquet'}' (format parquet)""")
    con.sql(f"""copy (select *, null::double as frequency_assigned, null::int as freq_seq_id, null::int as path_number,
                   null::varchar as changed_fields, null::varchar as license_status_before,
                   null::varchar as license_status_after, null::double as latitude_before,
                   null::double as longitude_before, null::double as latitude_after, null::double as longitude_after
            from (values
            (date '2026-11-29', date '2026-11-22', 'licence', 'update', 7, 'WQOLD01', 1, null::int),
            (date '2026-11-29', date '2026-11-22', 'location', 'insert', 7, 'WQNEW01', null, 2),
            (date '2026-11-29', date '2026-11-22', 'antenna', 'insert', 7, 'WQNEW01', null, 2),
            (date '2026-11-29', date '2026-11-22', 'licence', 'update', 8, 'WQBLANK', null, null))
            t(change_date, previous_snapshot_date, entity, change_type, unique_system_identifier, call_sign,
              antenna_number, location_number))
        to '{g / 'uls_fact_change.parquet'}' (format parquet)""")
    return g


def test_service_is_the_one_in_force_that_week_and_a_licence_counts_once(tmp_path):
    g = _uls_gold(tmp_path)
    rd = site_changes._Reader(tmp_path / "gold", g)
    assert rd.has_uls and not rd.has_asr
    n = site_changes._licence_csv(rd, date(2026, 11, 29), tmp_path / "licences.csv")
    assert n == 4
    codes = {r["unique_system_identifier"]: r["radio_service_code"] for r in _csv(tmp_path / "licences.csv")}
    assert codes == {"7": "MG", "8": ""}  # 7: not 12-06's CF; 8: its latest version leaves it blank
    agg = site_changes._licence_aggregates(rd, date(2026, 11, 29))
    assert [(t["unique_system_identifier"], t["records"]) for t in agg["top_licences"]] == [(7, 3), (8, 1)]
    assert [(x["radio_service_code"], x["records_changed"]) for x in agg["by_service"]] == [("MG", 3), ("??", 1)]


def test_sources_name_the_fcc_files_and_a_release_tag_only_once_released(root, out, tmp_path):
    src = _read(out / "changes" / f"{WEEK}.json")["sources"]
    snaps = {(f["source"], f["snapshot_date"]) for f in src["fcc_files"]}
    assert {s for _, s in snaps} == {"2026-11-22", WEEK}
    assert all(f["sha256"] for f in src["fcc_files"])
    assert [q["table"] for q in src["bigquery"]] == ["computational-experiments.fcc_wireless.fact_registration_change",
                                                    "computational-experiments.fcc_wireless.uls_fact_change"]
    assert src["hugging_face"]["tag"] is None, "no published.json in the sample"
    marker = root / "release" / WEEK / "published.json"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("{}")
    try:
        site_export.export(root / "gold", tmp_path, uls_gold=root / "uls" / "gold", gate="linked")
        hf = _read(tmp_path / "changes" / f"{WEEK}.json")["sources"]["hugging_face"]
        assert hf["tag"] == f"snapshot-{WEEK}" and hf["tag_url"].endswith(f"/tree/snapshot-{WEEK}")
    finally:
        marker.unlink()
