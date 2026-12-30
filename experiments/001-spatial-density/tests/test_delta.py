"""The weekly delta: uls_fact_change and fact_registration_change, and ``fccasr delta``."""

from datetime import date
from pathlib import Path

import duckdb
import pyarrow as pa
import pytest

from fccasr import delta, scd2
from fccasr import pipeline as asr_pipeline
from fccasr import sample as asr_sample
from fccasr.cli import main
from fccasr.uls import gold, pipeline, sample

SPEC = scd2.SCD2Spec(name="uls_location", key=("unique_system_identifier", "location_number"),
                     tracked=("latitude", "longitude", "location_state"), carried=("call_sign",))
D1, D2, D3 = date(2026, 11, 29), date(2026, 12, 6), date(2026, 12, 13)


def _snap(rows):
    return pa.Table.from_pylist(rows, schema=pa.schema([
        ("unique_system_identifier", pa.int64()), ("location_number", pa.int32()),
        ("latitude", pa.float64()), ("longitude", pa.float64()), ("location_state", pa.string()),
        ("call_sign", pa.string())]))


def _loc(usi, n, lat=38.0, lon=-97.0, state="KS", call="WQAA001"):
    return {"unique_system_identifier": usi, "location_number": n, "latitude": lat, "longitude": lon,
            "location_state": state, "call_sign": call}


@pytest.fixture(scope="module")
def changes():
    h = None
    for d, rows in ((D1, [_loc(1, 1), _loc(1, 2), _loc(2, 1), _loc(3, 1)]),
                    # 1/1 moves; 1/2 is dropped; 2/1 stays put but its call sign (carried) changes;
                    # 4/1 is new; 3/1 keeps a bad latitude out of the coordinates
                    (D2, [_loc(1, 1, lat=38.5), _loc(2, 1, call="WQZZ999"), _loc(3, 1, lat=95.0),
                          _loc(4, 1, state="NE")]),
                    # 1/2 comes back; nothing else changes
                    (D3, [_loc(1, 1, lat=38.5), _loc(1, 2), _loc(2, 1, call="WQZZ999"), _loc(3, 1, lat=95.0),
                          _loc(4, 1, state="NE")])):
        h = scd2.merge(SPEC, h, _snap(rows), d)
    con = duckdb.connect()
    con.register("h", h)
    pairs = gold.snapshot_pairs(scd2.merged_snapshots(h))
    assert pairs == [(D1.isoformat(), D2.isoformat()), (D2.isoformat(), D3.isoformat())]
    rel = con.sql(gold.change_sql(SPEC, "h", pairs))
    return [dict(zip(rel.columns, r)) for r in rel.order("change_date, unique_system_identifier, location_number")
            .fetchall()]


def test_adds_removes_and_edits_between_consecutive_snapshots(changes):
    got = [(c["change_date"], c["previous_snapshot_date"], c["unique_system_identifier"], c["location_number"],
            c["change_type"], c["changed_fields"]) for c in changes]
    assert got == [
        (D2, D1, 1, 1, "update", "latitude"),
        (D2, D1, 1, 2, "delete", None),
        (D2, D1, 3, 1, "update", "latitude"),
        (D2, D1, 4, 1, "insert", None),
        (D3, D2, 1, 2, "insert", None),  # back after a week away: a new version, so an insert
    ]


def test_carried_fields_and_unchanged_records_make_no_rows(changes):
    assert not [c for c in changes if c["unique_system_identifier"] == 2]


def test_rows_carry_versions_coordinates_and_entity(changes):
    moved = changes[0]
    assert moved["entity"] == "location" and moved["call_sign"] == "WQAA001"
    assert (moved["latitude_before"], moved["latitude_after"]) == (38.0, 38.5)
    assert moved["version_sk_before"] and moved["version_sk_after"]
    assert moved["version_sk_before"] != moved["version_sk_after"]
    assert moved["change_date_key"] == 20261206
    assert moved["antenna_number"] is None and moved["license_status_before"] is None
    bad = changes[2]  # a latitude of 95 is not a location: null here, as filed in silver
    assert (bad["latitude_before"], bad["latitude_after"], bad["longitude_after"]) == (38.0, None, None)
    gone, new = changes[1], changes[3]
    assert gone["version_sk_after"] is None and gone["latitude_after"] is None
    assert new["version_sk_before"] is None and new["latitude_after"] == 38.0


def test_versions_rebuilt_from_dated_events_are_not_changes():
    h = scd2.merge(SPEC, None, _snap([_loc(1, 1)]), D2)
    events = pa.Table.from_pylist([dict(_loc(1, 1, lat=37.0), event_date=date(2020, 1, 1))])
    h = scd2.seed_from_events(SPEC, h, events, "backfill_application")
    h = scd2.merge(SPEC, h, _snap([_loc(1, 1)]), D3)
    con = duckdb.connect()
    con.register("h", h)
    sql = gold.change_sql(SPEC, "h", gold.snapshot_pairs(scd2.merged_snapshots(h)))
    assert con.sql(sql).fetchall() == []


def test_one_snapshot_gives_an_empty_table_with_the_full_schema():
    con = duckdb.connect()
    rel = con.sql(gold.change_sql(SPEC, "", []))
    assert rel.fetchall() == [] and "changed_fields" in rel.columns and "freq_seq_id" in rel.columns


@pytest.fixture(scope="module")
def root(tmp_path_factory) -> Path:
    r = tmp_path_factory.mktemp("delta") / "data"
    asr_sample.write_sample(r / "raw")
    asr_pipeline.rebuild(r)
    sample.write_sample(pipeline.paths(r)["raw"])
    pipeline.rebuild(r)
    return r


def test_uls_gold_holds_the_sample_week(root):
    rows = duckdb.sql(f"""select entity, change_type, unique_system_identifier, changed_fields,
                                 license_status_before, license_status_after
                          from '{root}/uls/gold/uls_fact_change.parquet' order by entity""").fetchall()
    assert rows == [("antenna", "update", 5001, "azimuth", None, None),
                    ("licence", "update", 5003, "license_status,cancellation_date", "A", "C")]


def test_summary_counts_the_latest_week(root):
    out = delta.summary(root)
    assert out["change_date"] == "2026-11-29" and not out["missing"]
    assert out["asr"] == {"delete": 1, "height_change": 1, "insert": 1, "owner_change": 1,
                          "relocate": 1, "status_change": 1}
    assert out["uls"]["by_entity"] == {"antenna": {"update": 1}, "licence": {"update": 1}}
    assert out["uls"]["updated_fields"]["licence"] == {"cancellation_date": 1, "license_status": 1}
    assert out["uls"]["licence_status_moves"] == {"A>C": 1}
    assert out["weeks"]["uls"] == [{"change_date": "2026-11-29", "previous_snapshot_date": "2026-11-22",
                                    "rows": 2}]
    assert delta.summary(root, date(2026, 11, 22))["asr"] == {}


def test_delta_command_is_read_only_and_says_when_a_fact_is_missing(root, tmp_path, capsys):
    before = sorted(p for p in root.rglob("*") if p.is_file())
    main(["--data", str(root), "delta"])
    assert '"change_date": "2026-11-29"' in capsys.readouterr().out
    assert sorted(p for p in root.rglob("*") if p.is_file()) == before
    with pytest.raises(SystemExit) as exc:
        main(["--data", str(tmp_path), "delta"])
    assert exc.value.code == 2
