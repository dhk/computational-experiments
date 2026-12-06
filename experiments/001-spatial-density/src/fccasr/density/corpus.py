"""The point corpus: contiguous-US structures projected to an equal-area plane.

Coordinates are projected from NAD83 geographic (EPSG:4269, the datum ASR
coordinates are published in) to NAD83 / Conus Albers (EPSG:5070) and
expressed in international miles (1 mi = 1,609.344 m). The plane's origin is
the projection's own: 23°N, 96°W, false easting and northing zero. Windows
and grid cells are anchored at that origin.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..bigquery import GOLD_DATASET

METRES_PER_MILE = 1609.344
SOURCE_CRS = "EPSG:4269"   # NAD83 geographic
PLANE_CRS = "EPSG:5070"    # NAD83 / Conus Albers, equal area, metres

# Contiguous US: the 48 states and DC. Everything else (AK, HI, PR, territories,
# unknown state codes) is excluded and counted in ``exclusions``.
CONUS = frozenset(["AL", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY"])
# A coarse envelope round the contiguous US, to catch coordinates that a state
# code alone would let through (a swapped sign, a missing digit).
CONUS_ENVELOPE = (24.3, 49.5, -125.0, -66.8)  # lat_min, lat_max, lon_min, lon_max


@dataclass
class Corpus:
    ids: list[str]
    lat: np.ndarray
    lon: np.ndarray
    x: np.ndarray            # miles east of the projection origin
    y: np.ndarray            # miles north of the projection origin
    state: list[str]
    snapshot_date: str | None
    source: str
    exclusions: dict = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.ids)


def _transformer():
    from pyproj import Transformer
    return Transformer.from_crs(SOURCE_CRS, PLANE_CRS, always_xy=True)


def project(lat, lon) -> tuple[np.ndarray, np.ndarray]:
    """Latitude/longitude (degrees) to plane x/y in miles."""
    x, y = _transformer().transform(np.asarray(lon, dtype=float), np.asarray(lat, dtype=float))
    return np.asarray(x) / METRES_PER_MILE, np.asarray(y) / METRES_PER_MILE


def unproject(x, y) -> tuple[np.ndarray, np.ndarray]:
    """Plane x/y in miles back to latitude/longitude (degrees)."""
    lon, lat = _transformer().transform(np.asarray(x, dtype=float) * METRES_PER_MILE,
                                        np.asarray(y, dtype=float) * METRES_PER_MILE,
                                        direction="INVERSE")
    return np.asarray(lat), np.asarray(lon)


def distortion(lat, lon) -> dict:
    """Linear scale factors of the projection at the corpus points.

    Albers is equal area, so area is exact everywhere; distances along
    meridians and parallels are stretched in opposite directions away from the
    standard parallels (29.5°N and 45.5°N). A square of nominal width w miles
    on the plane is therefore up to this much off on the ground.
    """
    from pyproj import Proj
    f = Proj(PLANE_CRS).get_factors(np.asarray(lon, dtype=float), np.asarray(lat, dtype=float))
    out = {}
    for name in ("meridional_scale", "parallel_scale", "areal_scale"):
        v = np.asarray(getattr(f, name))
        out[name] = {"min": float(v.min()), "max": float(v.max()),
                     "p01": float(np.percentile(v, 1)), "p99": float(np.percentile(v, 99))}
    return out


def from_rows(rows: list[dict], snapshot_date: str | None, source: str) -> Corpus:
    """Keep contiguous-US points with valid coordinates, deduplicated by registration number."""
    seen: set[str] = set()
    excl = {"duplicate_id": 0, "missing_coordinates": 0, "outside_conus_state": 0, "outside_envelope": 0}
    ids, lat, lon, state = [], [], [], []
    lat0, lat1, lon0, lon1 = CONUS_ENVELOPE
    for r in rows:
        rid = str(r["registration_number"])
        if rid in seen:
            excl["duplicate_id"] += 1
            continue
        seen.add(rid)
        la, lo = r.get("latitude"), r.get("longitude")
        if la is None or lo is None:
            excl["missing_coordinates"] += 1
            continue
        st = (r.get("state") or "").strip()
        if st not in CONUS:
            excl["outside_conus_state"] += 1
            continue
        la, lo = float(la), float(lo)
        if not (lat0 <= la <= lat1 and lon0 <= lo <= lon1):
            excl["outside_envelope"] += 1
            continue
        ids.append(rid)
        lat.append(la)
        lon.append(lo)
        state.append(st)
    lat_a, lon_a = np.array(lat), np.array(lon)
    x, y = project(lat_a, lon_a)
    excl["input_rows"] = len(rows)
    return Corpus(ids, lat_a, lon_a, x, y, state, snapshot_date, source, excl)


def rows_from_pack(path: Path) -> tuple[list[dict], str | None]:
    """Rows from a ``towers.json`` written by ``fccasr render`` (the published map's data)."""
    d = json.loads(Path(path).read_text())
    states = d["dict"]["state"]
    rows = [{"registration_number": r, "latitude": la, "longitude": lo, "state": states[s]}
            for r, la, lo, s in zip(d["reg"], d["lat"], d["lon"], d["s"])]
    return rows, d["meta"].get("snapshot_date")


def load(source: str, *, data_root: Path | None = None, pack: Path | None = None,
         project_id: str | None = None, dataset: str = GOLD_DATASET, snapshot_date=None) -> Corpus:
    """Load the corpus from gold Parquet, BigQuery, or a rendered ``towers.json``."""
    if source == "pack":
        rows, snap = rows_from_pack(pack)
        return from_rows(rows, snap, "towers.json from fccasr render (5-decimal coordinates)")
    from ..render import data as rdata
    if source == "parquet":
        tbl = rdata.towers_from_parquet(Path(data_root) / "gold", snapshot_date)
        label = "ASR gold Parquet"
    elif source == "bigquery":
        tbl = rdata.towers_from_bigquery(project_id, dataset, snapshot_date)
        label = f"BigQuery {project_id}.{dataset}"
    else:
        raise ValueError(f"unknown source {source!r}")
    rows = tbl.to_pylist()
    snap = snapshot_date or (max(r["snapshot_date"] for r in rows) if rows else None)
    return from_rows(rows, str(snap) if snap else None, label)
