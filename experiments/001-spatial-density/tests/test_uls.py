"""ULS licence ingestion (issue #7), on synthetic files shaped like the FCC's; no network."""

import hashlib
import json
import re
from pathlib import Path

import duckdb
import pyarrow.parquet as pq
import pytest

from fccasr import pipeline as asr_pipeline
from fccasr import sample as asr_sample
from fccasr.render import data as rdata
from fccasr.render import views
from fccasr.uls import bigquery as uls_bq
from fccasr.uls import columns, pipeline, sample, silver
from fccasr.uls.acquire import acquire
from fccasr.uls.bronze import ULSSuppressions, build_bronze
from fccasr.uls.gold import GOLD_TABLES, build_gold
from fccasr.uls.layouts import FAMILIES, LAYOUTS

EXP = Path(__file__).resolve().parents[1]
LAST = sample.SNAPSHOTS[-1]


@pytest.fixture(scope="module")
def root(tmp_path_factory) -> Path:
    """ASR and ULS samples built through every layer."""
    r = tmp_path_factory.mktemp("uls") / "data"
    asr_sample.write_sample(r / "raw")
    asr_pipeline.rebuild(r)
    sample.write_sample(pipeline.paths(r)["raw"])
    pipeline.rebuild(r)
    return r


@pytest.fixture
def sql(root):
    con = duckdb.connect()
    p = pipeline.paths(root)

    def run(q: str):
        for k in ("bronze", "silver", "gold"):
            q = q.replace(f"${k}", str(p[k]))
        return con.sql(q).fetchall()
    return run


def test_layouts_match_the_fcc_2026_07_07_definitions():
    assert {rt: len(v) for rt, v in LAYOUTS.items()} == {"HD": 59, "EN": 30, "LO": 51, "AN": 38, "FR": 30,
                                                         "PA": 24, "EM": 16}
    pos = lambda rt, name: [f.name for f in LAYOUTS[rt]].index(name) + 1
    assert pos("LO", "tower_registration_number") == 38 and pos("LO", "lat_degrees") == 20
    assert (pos("AN", "beamwidth"), pos("AN", "azimuth"), pos("AN", "maximum_erp")) == (17, 19, 38)
    assert (pos("FR", "frequency_assigned"), pos("FR", "power_erp")) == (11, 17)
    assert pos("PA", "receiver_location_number") == 10 and pos("HD", "radio_service_code") == 7
    kinds = {f.name: f.kind for f in LAYOUTS["HD"]}
    assert kinds["grant_date"] == "date" and kinds["unique_system_identifier"] == "int"
    assert {f.name: f.kind for f in LAYOUTS["EN"]}["status_date"] == "timestamp"


def test_acquire_records_provenance(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    sample._zip(src / FAMILIES["micro"], sample.families(LAST)["micro"])
    snap_dir = acquire(tmp_path / "raw", base_url=src.as_uri() + "/", families=("micro",), via="python",
                       snapshot_date=LAST)
    files = json.loads((snap_dir / "manifest.json").read_text())["files"]
    assert files["micro"]["sha256"] == hashlib.sha256((src / "l_micro.zip").read_bytes()).hexdigest()
    with pytest.raises(ValueError):
        acquire(tmp_path / "raw", base_url=src.as_uri() + "/", families=("tv",))


def test_bronze_keeps_every_field_with_lineage(root, sql):
    report = json.loads((pipeline.paths(root)["reports"] / f"{LAST}.json").read_text())["bronze"]
    assert report["micro:members_not_ingested"] == ["CO.DAT"]
    assert report["lmpriv:uls_en"]["long_rows"] == 1
    rows = sql(f"select _source_family, phone, email from read_parquet('$bronze/uls_en/{LAST}/*.parquet') "
               "where entity_type = 'CL'")
    assert ("micro", "5550101", "jo@example.invalid") in rows
    assert sql(f"select count(*) from read_parquet('$bronze/uls_hd/{LAST}/*.parquet') where sex = 'F'")[0][0] == 3


def test_suppression_by_call_sign_reaches_every_record_type(tmp_path):
    snap_dir = sample.write_sample(tmp_path / "raw")[0]
    sup = ULSSuppressions({"call_sign": {"WQAA001"}, "unique_system_identifier": set()})
    report = build_bronze(snap_dir, tmp_path / "bronze", sample.SNAPSHOTS[0], suppressions=sup)
    assert report["micro:uls_pa"]["suppressed"] == 2 and report["micro:uls_pa"]["rows"] == 0
    assert report["micro:uls_lo"]["suppressed"] == 2


def test_silver_drops_contact_details_demographics_and_individuals_names(root, sql):
    p = pipeline.paths(root)["silver"]
    for rt, cols in silver.BRONZE_ONLY.items():
        names = set(pq.read_schema(p / f"uls_{rt.lower()}" / LAST.isoformat() / "data.parquet").names)
        assert not names & set(cols), rt
    rows = sql(f"select entity_type, entity_name, applicant_type_code from '$silver/uls_en/{LAST}/data.parquet'")
    assert all(not t.startswith("C") for t, _, _ in rows)  # contacts are gone
    assert all(name is None for _, name, a in rows if a in ("I", None))
    assert ("L", "EXAMPLE MICROWAVE LLC", "C") in rows
    rej = sql(f"select source_table, column_name, reason from '$silver/uls_rejects/{LAST}/data.parquet'")
    assert ("uls_en", "*", "too many fields; record kept only in bronze") in rej
    assert ("uls_an", "azimuth", "unparseable decimal") in rej


def test_licensee_name_withheld_for_individuals_and_missing_types():
    con = duckdb.connect()
    cases = {"I": True, "i": True, " I ": True, None: True, "": True, "  ": True, "C": False, "P": False}
    for code, withheld in cases.items():
        got = con.execute(f"select {silver.licensee_name_withheld('t')} from (select ?::varchar as t)", [code]).fetchone()[0]
        assert got is withheld, code


def test_asr_number_normalised_to_seven_digits():
    con = duckdb.connect()
    cases = {"1000001": "1000001", "01000002": "1000002", " 0001000003 ": "1000003", "A1000004": "1000004",
             "12345678": None, "": None, "0000000": None, None: None}
    for raw, want in cases.items():
        got = con.execute(f"select {silver.ASR_NUMBER} from (select ?::varchar as tower_registration_number)",
                          [raw]).fetchone()[0]
        assert got == want, raw


def test_not_applicable_tower_numbers_are_null_and_not_rejected(sql):
    con = duckdb.connect()
    expr = silver.NOT_APPLICABLE.format(col="x")
    cases = {"N/A": True, "NA": True, "n/a": True, " N / A ": True, "N.A.": True,
             "12345678": False, "1000001": False, "NAB": False, "": False}
    for raw, want in cases.items():
        assert con.execute(f"select {expr} from (select ?::varchar as x)", [raw]).fetchone()[0] is want, raw
    rows = sql(f"select tower_registration_number, asr_registration_number from '$silver/uls_lo/{LAST}/data.parquet' "
               "where unique_system_identifier = 5002 and location_number = 1")
    assert rows == [(None, None)]
    assert sql(f"select count(*) from '$silver/uls_rejects/{LAST}/data.parquet' "
               "where column_name = 'tower_registration_number'")[0][0] == 0


def test_timestamps_with_fractional_seconds_parse(sql):
    con = duckdb.connect()
    expr = silver.typed_expr(next(f for f in LAYOUTS["EM"] if f.name == "status_date"))
    for raw in ("2006-06-23 14:59:05.186", "2025-01-18 15:08:05.373", "2006-06-23 14:59:05",
                "06/23/2006 14:59:05.1", "06/23/2006"):
        assert con.execute(f"select {expr} from (select ?::varchar as status_date)", [raw]).fetchone()[0], raw
    rows = sql(f"select cast(status_date as varchar) from '$silver/uls_em/{LAST}/data.parquet' "
               "where unique_system_identifier = 5001")
    assert rows == [("2006-06-23 14:59:05.186",)]
    assert sql(f"select count(*) from '$silver/uls_rejects/{LAST}/data.parquet' "
               "where column_name = 'status_date'")[0][0] == 0


def test_scd2_tracks_a_turned_antenna_and_a_cancelled_licence(sql):
    rows = sql("select azimuth, valid_from, valid_to from '$silver/uls_antenna_history_scd2.parquet' "
               "where unique_system_identifier = 5001 and location_number = 1 order by valid_from")
    assert [(float(a), str(f), str(t)) for a, f, t in rows] == [(0.0, "2026-11-22", "2026-11-29"),
                                                               (2.0, "2026-11-29", "None")]
    rows = sql("select license_status, is_current from '$silver/uls_licence_history_scd2.parquet' "
               "where unique_system_identifier = 5003 order by valid_from")
    assert rows == [("A", False), ("C", True)]


def test_bridge_links_locations_to_asr_structures_with_evidence(sql):
    rows = {(u, l): (q, d) for u, l, q, d in sql(
        f"select unique_system_identifier, location_number, match_quality, distance_m "
        f"from '$gold/uls_bridge_structure_location.parquet' where snapshot_date = '{LAST}'")}
    assert rows[(5001, 1)][0] == "confirmed" and rows[(5001, 1)][1] < 150
    assert rows[(5001, 2)][0] == "near"  # ASR's point is array position 1, about 925 m north
    assert rows[(5002, 1)] == ("no_asr_number", None)
    assert rows[(5002, 2)] == ("asr_number_not_found", None)
    assert rows[(5003, 1)][0] == "near"  # 1000003 left ASR, but its structure is still known


def test_gold_without_asr_says_so(root, tmp_path):
    report = build_gold(pipeline.paths(root)["silver"], tmp_path / "gold", tmp_path / "no-asr")
    qualities = {r["match_quality"] for r in pq.read_table(tmp_path / "gold" / "uls_bridge_structure_location.parquet").to_pylist()}
    assert qualities == {"asr_not_built", "no_asr_number"} and report["uls_fact_antenna_snapshot"] == 14


def test_antenna_and_path_facts(sql):
    rows = sql(f"select call_sign, azimuth, beamwidth, frequency_min_mhz, frequency_max_mhz, frequency_count, max_erp_w "
               f"from '$gold/uls_fact_antenna_snapshot.parquet' where snapshot_date = '{LAST}' "
               "and unique_system_identifier = 5002 and location_number = 1 and antenna_number = 1")
    assert [tuple(float(x) if not isinstance(x, str) else x for x in r) for r in rows] == \
        [("WQBB002", 0.0, 65.0, 460.125, 465.125, 2.0, 100.0)]
    paths = sql(f"select path_number, length_km, bearing_deg, transmit_registration_number, receiver_registration_number "
                f"from '$gold/uls_fact_microwave_path.parquet' where snapshot_date = '{LAST}' order by 1")
    assert paths == [(1, pytest.approx(111.195, abs=0.01), 0.0, "1000001", "1000002"),
                     (2, pytest.approx(111.195, abs=0.01), 180.0, "1000002", "1000001")]


def test_link_report_gives_rates_and_distances(root):
    link = json.loads((pipeline.paths(root)["reports"] / f"{LAST}.json").read_text())["gold"]["link"]
    last = link[-1]
    assert (last["locations"], last["with_asr_number"], last["resolved_to_structure"]) == (5, 4, 3)
    assert last["pct_of_cited_resolved"] == 75.0 and last["distance_m_max"] > 900


def test_renderer_packs_active_beams_linked_to_towers(root):
    towers = rdata.pack_towers(rdata.towers_from_parquet(root / "gold"), None, "test")
    ants, paths = rdata.beams_from_parquet(pipeline.paths(root)["gold"])
    beams = rdata.pack_beams(ants, paths, towers, "test")
    calls = set(beams["ant"]["call"])
    assert "KCCC003" not in calls  # cancelled licence
    # every antenna belongs to exactly one structure or one licence site
    assert all((t >= 0) != (s >= 0) for t, s in zip(beams["ant"]["tower"], beams["ant"]["site"]))
    reg = {towers["reg"][t] for t in beams["ant"]["tower"] if t >= 0}
    assert reg == {"1000001", "1000002"}
    off = sum(t < 0 for t in beams["ant"]["tower"])
    assert beams["meta"]["antennas_not_on_a_structure"] == off
    assert beams["meta"]["sites"] == len(beams["sites"]["lat"]) == len({s for s in beams["ant"]["site"] if s >= 0})
    assert beams["path"]["tower"] == [towers["reg"].index("1000001"), towers["reg"].index("1000002")]
    assert beams["dict"]["svc"][beams["ant"]["svc"][0]] == "Microwave (MG)"



def test_licences_link_to_their_fcc_record(root, sql):
    from fccasr.uls.gold import ULS_RECORD_URL

    assert ULS_RECORD_URL == "https://wireless2.fcc.gov/UlsApp/UlsSearch/license.jsp?licKey="
    rows = sql("select unique_system_identifier, uls_record_url from '$gold/uls_dim_licence.parquet'")
    assert rows and all(url == f"{ULS_RECORD_URL}{usi}" for usi, url in rows)
    towers = rdata.pack_towers(rdata.towers_from_parquet(root / "gold"), None, "test")
    ants, paths = rdata.beams_from_parquet(pipeline.paths(root)["gold"])
    beams = rdata.pack_beams(ants, paths, towers, "test")
    assert beams["meta"]["uls_record_url"] == ULS_RECORD_URL
    for kind in ("ant", "path"):
        assert len(beams[kind]["usi"]) == len(beams[kind]["call"])
    known = dict(sql("select call_sign, unique_system_identifier from '$gold/uls_dim_licence.parquet'"))
    assert all(known[c] == u for c, u in zip(beams["ant"]["call"], beams["ant"]["usi"]))


def test_beam_views():
    cmds = views.view_commands("p", "fcc_wireless", beams=True)
    assert len(cmds) == 3 and len(views.view_commands("p", "fcc_wireless")) == 1
    wedge = views.beam_wedge_view_sql("p")
    assert "v_beam_wedge" in wedge and "st_makepolygon" in wedge and "license_status = 'A'" in wedge
    # BigQuery has no radians() or degrees().
    assert "radians(" not in wedge and "degrees(" not in wedge
    assert "beamwidth < 360" in wedge and "not coverage" in wedge.lower()
    assert "st_makeline" in views.microwave_path_view_sql("p")


def test_every_derived_and_gold_column_is_described_and_private_fields_marked():
    schemas = uls_bq.sample_schemas()
    for t, schema in schemas["gold"].items():
        for f in schema:
            assert columns.entry(t, f.name), (t, f.name)
    for t, schema in schemas["silver"].items():
        rt = columns.record_type(t)
        source = {f.name for f in LAYOUTS[rt]} if rt and t.startswith("uls_") and len(t) == 6 else set()
        for f in schema:
            if f.name not in source:
                assert columns.entry(t, f.name), (t, f.name)
    for rt, cols in silver.BRONZE_ONLY.items():
        for c in cols:
            assert "private bronze" in columns.describe("bronze", f"uls_{rt.lower()}", c), c
    # The committed DDL is current.
    for layer, tables in schemas.items():
        sql = (EXP / "bigquery" / "ddl" / f"uls_{layer}.sql").read_text()
        for t, schema in tables.items():
            assert uls_bq.table_ddl("computational-experiments", layer, t, schema) in sql, (layer, t)
    gold_sql = (EXP / "bigquery" / "ddl" / "uls_gold.sql").read_text()
    assert set(re.findall(r"fcc_wireless\.(\w+)`", gold_sql)) == set(GOLD_TABLES)
    assert not re.search(r"`(email|phone|street_address|sex|convicted)`", (EXP / "bigquery/ddl/uls_silver.sql").read_text())


def test_frequency_records_told_apart_by_sequence_number_are_all_kept():
    con = duckdb.connect()
    con.sql("""create table fr as select * from (values
        (1, 1, 1, 6000.0, 1, 'micro', 1), (1, 1, 1, 6000.0, 2, 'micro', 2),
        (1, 1, 1, 6000.0, null, 'micro', 3), (1, 1, 1, 6000.0, 2, 'micro', 4))
        t(unique_system_identifier, location_number, antenna_number, frequency_assigned, freq_seq_id,
          source_family, _line_number)""")
    spec, report = silver.FREQUENCY, {}
    key = ", ".join(spec.key)
    view = silver._dedup(con, "fr", spec.key, key, report, spec.name, spec.nullable_key)
    assert con.sql(f"select freq_seq_id from {view} order by freq_seq_id nulls last").fetchall() == [(1,), (2,), (None,)]
    assert report["uls_frequency_duplicate_keys"] == 1  # only the repeated sequence number 2


def test_history_written_with_an_older_key_is_refused(tmp_path):
    import pyarrow as pa

    from fccasr import scd2
    old = tmp_path / "uls_frequency_history_scd2.parquet"
    pq.write_table(pa.table({"unique_system_identifier": [1]}), old)
    with pytest.raises(ValueError, match="freq_seq_id"):
        scd2.merge_file(duckdb.connect(), silver.FREQUENCY, "s", old, LAST)


@pytest.mark.parametrize("azimuth, beamwidth, code, deg", [
    (0, 65, "directional", 0.0),
    (359.9, 65, "directional", 359.9),
    (360, 360, "omnidirectional", None),
    (360, None, "omnidirectional", None),
    (360, 65, "directional", 0.0),       # a real sector filed as 360 is due north
    (360, 0, "omnidirectional", None),   # no usable sector, so the FCC code stands
    (999, 30, "no_fixed_azimuth", None),
    (999, 360, "no_fixed_azimuth", None),
    (999.9, 30, "invalid", None),       # the field is decimal(4,1), so 999.9 is its ceiling
    (400.5, 30, "invalid", None),
    (-5, 30, "invalid", None),
    (None, 30, "missing", None),
])
def test_azimuth_codes_follow_fcc_schedule_i(azimuth, beamwidth, code, deg):
    """Issue #62: Form 601 Schedule I files 360 for omnidirectional and 999 for no fixed azimuth."""
    from fccasr.uls.gold import AZIMUTH_CODES, azimuth_code_sql, azimuth_deg_sql
    az = "null" if azimuth is None else f"cast({azimuth} as decimal(4,1))"
    bw = "null" if beamwidth is None else f"cast({beamwidth} as decimal(4,1))"
    got = duckdb.sql(f"select {azimuth_code_sql()}, {azimuth_deg_sql()} "
                     f"from (select {az} as azimuth, {bw} as beamwidth)").fetchone()
    assert got[0] == code and code in AZIMUTH_CODES
    assert (None if got[1] is None else float(got[1])) == deg


def test_gold_antennas_keep_the_filed_azimuth_beside_the_decoded_one(sql):
    rows = sql(f"select azimuth, azimuth_code, azimuth_deg from '$gold/uls_fact_antenna_snapshot.parquet' "
               f"where snapshot_date = '{LAST}'")
    assert rows and {r[1] for r in rows} <= {"directional", "omnidirectional", "no_fixed_azimuth", "invalid", "missing"}
    for az, code, deg in rows:
        if code == "directional" and az != 360:
            assert deg == az
        else:
            assert deg is None or (az == 360 and deg == 0)
    cols = [c[0] for c in sql("describe select * from '$gold/uls_fact_antenna_snapshot.parquet'")]
    assert cols[cols.index("azimuth"):cols.index("azimuth") + 3] == ["azimuth", "azimuth_code", "azimuth_deg"]


def test_path_bearing_never_rounds_up_to_360():
    from fccasr.uls.gold import _bearing, _bearing_deg
    # Due north but a hair west: 359.97 degrees, which rounds to 360.0 without the modulo.
    [(raw, b)] = duckdb.sql(f"select round({_bearing('0.0', '0.0', '10.0', '-0.005')}, 1), "
                            f"{_bearing_deg('0.0', '0.0', '10.0', '-0.005')}").fetchall()
    assert raw == 360.0
    assert b == 0.0
