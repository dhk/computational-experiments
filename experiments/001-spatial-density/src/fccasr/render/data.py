"""Pull the current tower corpus out of gold and pack it for the browser.

One SQL statement serves both engines: DuckDB over the local gold Parquet, and
BigQuery over the published ``fcc_asr`` dataset. Only gold columns are used,
so nothing from bronze (owners' contact details) can reach a rendered page.
"""

from __future__ import annotations

import json
import math
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb
import pyarrow as pa

from ..schema import STRUCTURE_GROUPS, structure_group, structure_type_label

CREDIT = ("Source: FCC Antenna Structure Registration, via Experiment 001 "
          "(github.com/dhk/computational-experiments). Data licensed CC BY 4.0.")
NOMINAL_NOTE = ("Wedges are nominal: each licensed antenna's azimuth and horizontal "
                "beamwidth drawn at a fixed length. They are not coverage: no power, "
                "terrain or propagation model is applied.")

# {fact}, {structure}, {owner}, {status} are table references; {snapshot} is a
# date literal expression or a subquery for the latest snapshot.
TOWER_SQL = """
select f.snapshot_date,
       f.registration_number,
       f.latitude,
       f.longitude,
       cast(f.overall_height_above_ground as float64) as height_agl_m,
       d.structure_type,
       d.structure_state_code as state,
       d.structure_city as city,
       o.entity_name as owner,
       f.status_code,
       s.status,
       s.date_constructed
from {fact} f
left join {structure} d on d.structure_sk = f.structure_sk
left join {owner} o on o.owner_sk = f.owner_sk
left join {status} s on s.status_sk = f.status_sk
where f.snapshot_date = {snapshot}
  and f.latitude is not null and f.longitude is not null
order by f.registration_number
"""


def _sql(fact: str, structure: str, owner: str, status: str, snapshot_date: date | None) -> str:
    snap = (f"date '{snapshot_date.isoformat()}'" if snapshot_date
            else f"(select max(snapshot_date) from {fact})")
    return TOWER_SQL.format(fact=fact, structure=structure, owner=owner, status=status, snapshot=snap)


def towers_from_parquet(gold_root: Path, snapshot_date: date | None = None) -> pa.Table:
    gold_root = Path(gold_root)
    con = duckdb.connect()
    for t in ("fact_registration_snapshot", "dim_structure", "dim_owner", "dim_status"):
        p = gold_root / f"{t}.parquet"
        if not p.exists():
            raise FileNotFoundError(f"{p} is missing: run `fccasr build` first")
        con.sql(f"create view {t} as select * from read_parquet('{p}')")
    sql = _sql("fact_registration_snapshot", "dim_structure", "dim_owner", "dim_status", snapshot_date)
    return con.sql(sql.replace("float64", "double")).to_arrow_table()


def bigquery_tower_sql(project: str, dataset: str = "fcc_asr", snapshot_date: date | None = None) -> str:
    q = lambda t: f"`{project}.{dataset}.{t}`"  # noqa: E731
    return _sql(q("fact_registration_snapshot"), q("dim_structure"), q("dim_owner"), q("dim_status"),
                snapshot_date)


def towers_from_bigquery(project: str, dataset: str = "fcc_asr", snapshot_date: date | None = None,
                         billing_project: str | None = None) -> pa.Table:
    """Run the tower query with the ``bq`` CLI (already authenticated on the machine)."""
    sql = bigquery_tower_sql(project, dataset, snapshot_date)
    cmd = ["bq", f"--project_id={billing_project or project}", "query", "--use_legacy_sql=false",
           "--format=json", "--max_rows=10000000", sql]
    out = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
    rows = json.loads(out or "[]")
    for r in rows:
        for k in ("latitude", "longitude", "height_agl_m"):
            r[k] = None if r.get(k) in (None, "") else float(r[k])
    return pa.Table.from_pylist(rows) if rows else pa.table({})


def _dict_encode(values: list) -> tuple[list[str], list[int]]:
    """Dictionary-encode, most frequent first, so the viewer can list values by count."""
    counts: dict[str, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    order = sorted(counts, key=lambda k: (-counts[k], k))
    index = {v: i for i, v in enumerate(order)}
    return order, [index[v] for v in values]


def pack_towers(tbl: pa.Table, snapshot_date: date | None, source: str, synthetic: bool = False) -> dict:
    """Columnar JSON: one array per field, categorical fields as indexes into ``dict``."""
    rows = tbl.to_pylist()
    owners, o_idx = _dict_encode([(r.get("owner") or "Unknown owner").strip() for r in rows])
    states, s_idx = _dict_encode([(r.get("state") or "??").strip() for r in rows])
    types, t_idx = _dict_encode([structure_type_label(r.get("structure_type")) for r in rows])
    statuses, st_idx = _dict_encode([(r.get("status") or r.get("status_code") or "Unknown") for r in rows])

    def h(v):
        return -1 if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), 1)

    snap = (snapshot_date.isoformat() if hasattr(snapshot_date, "isoformat")
            else (str(snapshot_date) if snapshot_date else None))
    return {
        "meta": {"snapshot_date": snap, "source": source, "synthetic": synthetic, "count": len(rows),
                 "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "credit": CREDIT, "nominal_note": NOMINAL_NOTE},
        "dict": {"owner": owners, "state": states, "type": types, "status": statuses,
                 # type_group[i] indexes ``group`` for type i, so the viewer can nest types
                 "group": STRUCTURE_GROUPS, "type_group": [STRUCTURE_GROUPS.index(structure_group(t)) for t in types]},
        "reg": [r["registration_number"] for r in rows],
        "lat": [round(float(r["latitude"]), 5) for r in rows],
        "lon": [round(float(r["longitude"]), 5) for r in rows],
        "h": [h(r.get("height_agl_m")) for r in rows],
        "o": o_idx, "s": s_idx, "t": t_idx, "st": st_idx,
    }


def empty_beams() -> dict:
    """No beam data: the ULS licence tables have not been built for this data root."""
    return {"meta": {"source": "none", "synthetic": False, "note": NOMINAL_NOTE},
            "dict": {"svc": []},
            "ant": {"tower": [], "lat": [], "lon": [], "az": [], "bw": [], "gain": [], "erp": [],
                    "f": [], "svc": [], "call": []},
            "path": {"tower": [], "lat0": [], "lon0": [], "lat1": [], "lon1": [], "f": [], "svc": [], "call": []}}


def wedge(lat: float, lon: float, azimuth: float, beamwidth: float, length_km: float,
          steps: int = 8) -> list[tuple[float, float]]:
    """Nominal sector polygon (lon, lat), closed, on a sphere. Mirrors the viewer's JS."""
    r = 6371.0088
    pts = [(lon, lat)]
    lat1, lon1 = math.radians(lat), math.radians(lon)
    d = length_km / r
    for i in range(steps + 1):
        b = math.radians(azimuth - beamwidth / 2 + beamwidth * i / steps)
        lat2 = math.asin(math.sin(lat1) * math.cos(d) + math.cos(lat1) * math.sin(d) * math.cos(b))
        lon2 = lon1 + math.atan2(math.sin(b) * math.sin(d) * math.cos(lat1),
                                 math.cos(d) - math.sin(lat1) * math.sin(lat2))
        pts.append((math.degrees(lon2), math.degrees(lat2)))
    pts.append((lon, lat))
    return pts


# Licensed antennas and microwave paths from the ULS gold facts, for one ULS
# snapshot. Active licences only (licence status A). The same SQL runs on DuckDB
# over <data>/uls/gold and on BigQuery over the gold dataset.
ANTENNA_SQL = """
select case when a.structure_sk is not null then a.asr_registration_number end as registration_number,
       a.latitude, a.longitude,
       cast(a.azimuth as float64) as az, cast(a.beamwidth as float64) as bw, cast(a.gain as float64) as gain,
       cast(a.max_erp_w as float64) as erp, cast(a.frequency_min_mhz as float64) as f,
       a.service_group, a.radio_service_code, a.call_sign
from {ant} a
where a.snapshot_date = {snapshot} and a.license_status = 'A'
  and a.latitude is not null and a.longitude is not null
order by a.unique_system_identifier, a.location_number, a.antenna_number
"""
PATH_SQL = """
select p.transmit_registration_number as registration_number,
       p.receiver_registration_number as receiver_registration_number,
       p.transmit_latitude as lat0, p.transmit_longitude as lon0,
       p.receiver_latitude as lat1, p.receiver_longitude as lon1,
       cast(p.frequency_min_mhz as float64) as f, p.service_group, p.radio_service_code, p.call_sign
from {path} p
where p.snapshot_date = {snapshot} and p.license_status = 'A'
  and p.transmit_latitude is not null and p.receiver_latitude is not null
order by p.unique_system_identifier, p.path_number
"""


def _beam_sql(template: str, table: str, fact_for_snapshot: str, snapshot_date: date | None) -> str:
    snap = (f"date '{snapshot_date.isoformat()}'" if snapshot_date
            else f"(select max(snapshot_date) from {fact_for_snapshot})")
    return template.format(ant=table, path=table, snapshot=snap)


def beams_from_parquet(uls_gold_root: Path, snapshot_date: date | None = None) -> tuple[pa.Table, pa.Table]:
    g = Path(uls_gold_root)
    ant, path = f"read_parquet('{g / 'uls_fact_antenna_snapshot.parquet'}')", \
        f"read_parquet('{g / 'uls_fact_microwave_path.parquet'}')"
    con = duckdb.connect()
    return (con.sql(_beam_sql(ANTENNA_SQL, ant, ant, snapshot_date).replace("float64", "double")).to_arrow_table(),
            con.sql(_beam_sql(PATH_SQL, path, ant, snapshot_date).replace("float64", "double")).to_arrow_table())


def beams_from_bigquery(project: str, dataset: str = "fcc_asr", snapshot_date: date | None = None,
                        bq: str = "bq") -> tuple[pa.Table, pa.Table]:
    ant, path = f"`{project}.{dataset}.uls_fact_antenna_snapshot`", f"`{project}.{dataset}.uls_fact_microwave_path`"
    out = []
    for sql in (_beam_sql(ANTENNA_SQL, ant, ant, snapshot_date), _beam_sql(PATH_SQL, path, ant, snapshot_date)):
        res = subprocess.run([bq, f"--project_id={project}", "query", "--use_legacy_sql=false", "--format=json",
                              "--max_rows=10000000", sql], check=True, capture_output=True, text=True)
        out.append(pa.Table.from_pylist(json.loads(res.stdout or "[]")))
    return out[0], out[1]


def _num(v, nd=1):
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), nd)


def pack_beams(antennas: pa.Table, paths: pa.Table, tower_pack: dict, source: str) -> dict:
    """Columnar JSON in the shape the viewer reads; ``tower`` indexes the tower pack.

    Only antennas on a structure in the tower pack, and paths with either end on one, are kept.
    The rest (most licensed locations cite no ASR number) cannot be filtered by any tower facet,
    and nationwide they run to millions of rows: hundreds of megabytes that a browser cannot
    parse or draw. ``meta`` counts what was left out."""
    tower_ix = {r: i for i, r in enumerate(tower_pack["reg"])}
    a_all, p_all = antennas.to_pylist(), paths.to_pylist()
    a_rows = [r for r in a_all if r["registration_number"] in tower_ix]
    p_tower = lambda r: tower_ix.get(r["registration_number"], tower_ix.get(r.get("receiver_registration_number"), -1))
    p_rows = [r for r in p_all if p_tower(r) >= 0]
    label = lambda r: f"{r.get('service_group') or 'Unknown service'} ({r.get('radio_service_code') or '??'})"
    svc, _ = _dict_encode([label(r) for r in a_rows + p_rows])
    svc_ix = {v: i for i, v in enumerate(svc)}
    ant = {"tower": [tower_ix[r["registration_number"]] for r in a_rows],
           "lat": [round(float(r["latitude"]), 5) for r in a_rows],
           "lon": [round(float(r["longitude"]), 5) for r in a_rows],
           "az": [_num(r["az"]) for r in a_rows], "bw": [_num(r["bw"]) for r in a_rows],
           "gain": [_num(r["gain"]) for r in a_rows], "erp": [_num(r["erp"]) for r in a_rows],
           "f": [_num(r["f"], 3) for r in a_rows], "svc": [svc_ix[label(r)] for r in a_rows],
           "call": [r["call_sign"] for r in a_rows]}
    path = {"tower": [p_tower(r) for r in p_rows],
            "lat0": [round(float(r["lat0"]), 5) for r in p_rows], "lon0": [round(float(r["lon0"]), 5) for r in p_rows],
            "lat1": [round(float(r["lat1"]), 5) for r in p_rows], "lon1": [round(float(r["lon1"]), 5) for r in p_rows],
            "f": [_num(r["f"], 3) for r in p_rows], "svc": [svc_ix[label(r)] for r in p_rows],
            "call": [r["call_sign"] for r in p_rows]}
    return {"meta": {"source": source, "synthetic": False, "note": NOMINAL_NOTE,
                     "linked_antennas": len(a_rows), "antennas": len(a_rows),
                     "antennas_not_on_a_structure": len(a_all) - len(a_rows),
                     "paths_not_on_a_structure": len(p_all) - len(p_rows)},
            "dict": {"svc": svc}, "ant": ant, "path": path}
