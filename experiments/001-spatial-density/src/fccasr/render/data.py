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

from ..schema import structure_type_label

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
        "dict": {"owner": owners, "state": states, "type": types, "status": statuses},
        "reg": [r["registration_number"] for r in rows],
        "lat": [round(float(r["latitude"]), 5) for r in rows],
        "lon": [round(float(r["longitude"]), 5) for r in rows],
        "h": [h(r.get("height_agl_m")) for r in rows],
        "o": o_idx, "s": s_idx, "t": t_idx, "st": st_idx,
    }


def empty_beams() -> dict:
    """Beam data comes from the ULS licence tables (issue #7); until then, none."""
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
