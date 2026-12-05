"""Write the grids themselves: every cell with its count and outline, for BigQuery and for the map.

``grid_cells.parquet`` holds one row per occupied cell of every layout: the
overlapping windows, the plain grids, native H3 cells and H3 neighbourhoods.
Outlines are WKT polygons in longitude/latitude (WGS 84 order, NAD83 values;
the two differ by about a metre). Square outlines are densified along each
edge because a straight edge on the Albers plane is a slight curve in
latitude/longitude.

``grids.json`` is the map's copy: the densest cells of the layouts worth
drawing, packed small, with the ten most distinct places at each layout marked
so the map can outline them.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from . import corpus as corpus_mod
from . import evaluate, h3cells, windows

MAP_TOP = 4000   # cells per layout sent to the map; all of them when a layout has fewer
MAP_OUTLINE = 10  # distinct densest places outlined on the map


def _edge_points(width: float) -> int:
    return 8 if width >= 50 else 2


def square_outlines(layout: windows.SquareLayout, keys: list[int], decimals: int | None = None) -> list[list[tuple]]:
    """Each cell's outline as a closed ring of (lon, lat), densified along the edges."""
    if not keys:
        return []
    k = _edge_points(layout.width)
    b = np.array([layout.bounds(key) for key in keys])            # n × (x0, y0, x1, y1)
    t = np.arange(k) / k
    x0, y0, x1, y1 = (b[:, i:i + 1] for i in range(4))
    xs = np.hstack([x0 + (x1 - x0) * t, np.repeat(x1, k, 1), x1 - (x1 - x0) * t, np.repeat(x0, k, 1)])
    ys = np.hstack([np.repeat(y0, k, 1), y0 + (y1 - y0) * t, np.repeat(y1, k, 1), y1 - (y1 - y0) * t])
    lat, lon = corpus_mod.unproject(xs.ravel(), ys.ravel())
    lat, lon = lat.reshape(xs.shape), lon.reshape(xs.shape)
    if decimals is not None:
        lat, lon = np.round(lat, decimals), np.round(lon, decimals)
    rings = []
    for i in range(len(keys)):
        ring = list(zip(lon[i].tolist(), lat[i].tolist()))
        rings.append(ring + [ring[0]])
    return rings


def h3_outlines(layout: h3cells.H3Layout, keys: list[int], decimals: int | None = None) -> list[list[tuple]]:
    import h3.api.basic_int as h3
    rings = []
    for key in keys:
        if layout.disk:
            pts = h3.cells_to_h3shape(h3.grid_disk(int(key), 1)).outer
        else:
            pts = h3.cell_to_boundary(int(key))
        ring = [(lng, lat) for lat, lng in pts]
        if decimals is not None:
            ring = [(round(a, decimals), round(b, decimals)) for a, b in ring]
        rings.append(ring + [ring[0]])
    return rings


def outlines(layout, keys, decimals=None):
    if isinstance(layout, windows.SquareLayout):
        return square_outlines(layout, keys, decimals)
    return h3_outlines(layout, keys, decimals)


def centers_latlng(layout, keys) -> tuple[np.ndarray, np.ndarray]:
    if isinstance(layout, windows.SquareLayout):
        c = np.array([layout.center(k) for k in keys])
        return corpus_mod.unproject(c[:, 0], c[:, 1])
    ll = np.array([layout.center_latlng(k) for k in keys])
    return ll[:, 0], ll[:, 1]


def family(layout) -> str:
    if isinstance(layout, windows.SquareLayout):
        return "overlap" if layout.overlap else "grid"
    return "h3_disk" if layout.disk else "h3"


def _ordered(counts: dict[int, int]) -> tuple[list[int], np.ndarray]:
    """Keys densest first, ties by key; and their counts."""
    items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [k for k, _ in items], np.array([v for _, v in items], dtype=np.int64)


def _wkt(ring) -> str:
    return "POLYGON((" + ", ".join(f"{x:.6f} {y:.6f}" for x, y in ring) + "))"


def cells_table(layouts, counts_by: dict, snapshot_date: str | None, widths_of) -> pa.Table:
    cols = {k: [] for k in ("snapshot_date", "layout", "family", "width_mi", "for_widths_mi", "cell_key",
                            "structures", "rank", "center_lat", "center_lon", "area_mi2", "boundary_wkt")}
    for lay in layouts:
        keys, counts = _ordered(counts_by[lay.name])
        lat, lon = centers_latlng(lay, keys)
        rings = outlines(lay, keys)
        if isinstance(lay, h3cells.H3Layout):
            areas = [lay.actual_area_mi2(k) for k in keys]
        else:
            areas = [lay.area] * len(keys)
        ranks = np.empty(len(counts), dtype=np.int64)
        # dense rank: equal counts share a rank
        _, inv = np.unique(-counts, return_inverse=True)
        ranks[:] = inv + 1
        n = len(keys)
        cols["snapshot_date"] += [snapshot_date] * n
        cols["layout"] += [lay.name] * n
        cols["family"] += [family(lay)] * n
        cols["width_mi"] += [lay.width if isinstance(lay, windows.SquareLayout) else None] * n
        cols["for_widths_mi"] += [widths_of(lay)] * n
        cols["cell_key"] += keys
        cols["structures"] += counts.tolist()
        cols["rank"] += ranks.tolist()
        cols["center_lat"] += lat.tolist()
        cols["center_lon"] += lon.tolist()
        cols["area_mi2"] += areas
        cols["boundary_wkt"] += [_wkt(r) for r in rings]
    schema = pa.schema([("snapshot_date", pa.string()), ("layout", pa.string()), ("family", pa.string()),
                        ("width_mi", pa.float64()), ("for_widths_mi", pa.list_(pa.float64())),
                        ("cell_key", pa.int64()), ("structures", pa.int64()), ("rank", pa.int64()),
                        ("center_lat", pa.float64()), ("center_lon", pa.float64()), ("area_mi2", pa.float64()),
                        ("boundary_wkt", pa.string())])
    return pa.table(cols, schema=schema)


def _label(lay) -> str:
    if isinstance(lay, windows.SquareLayout):
        return (f"{lay.width:g}-mile overlapping windows" if lay.overlap else f"{lay.width:g}-mile grid")
    return f"H3 resolution {lay.res} cells (about {lay.area:,.0f} mi²)"


def map_layers(layouts, widths_of) -> list:
    """The layouts drawn on the map: windows and grids at each width, and the nearest native H3."""
    keep = []
    for lay in layouts:
        if isinstance(lay, windows.SquareLayout) or not lay.disk and any(lay.res == h3cells.nearest_resolution(w * w) for w in widths_of(lay)):
            keep.append(lay)
    return keep


def map_pack(c, layouts, counts_by: dict, widths_of, top: int = MAP_TOP) -> dict:
    out = {"meta": {"snapshot_date": c.snapshot_date, "points": len(c),
                    "note": "Counts cover every registered structure in the contiguous US at this snapshot, "
                            "not the map's filters.",
                    "layers": []},
           "layers": {}}
    for lay in map_layers(layouts, widths_of):
        keys, counts = _ordered(counts_by[lay.name])
        shown_keys, shown_counts = keys[:top], counts[:top]
        rings = outlines(lay, shown_keys, decimals=4)
        # the most distinct densest places, by the same duplicate rule as the comparison
        width = lay.width if isinstance(lay, windows.SquareLayout) else max(widths_of(lay))
        lat, lon = centers_latlng(lay, shown_keys)
        x, y = corpus_mod.project(lat, lon)
        kept, _ = evaluate.distinct(x, y, range(len(shown_keys)), width, MAP_OUTLINE)
        out["meta"]["layers"].append({"id": lay.name, "label": _label(lay), "family": family(lay),
                                      "cells": len(keys), "shown": len(shown_keys),
                                      "max": int(counts[0]) if len(counts) else 0,
                                      "min_shown": int(shown_counts[-1]) if len(shown_counts) else 0})
        out["layers"][lay.name] = {"n": shown_counts.tolist(), "top": kept,
                                   "poly": [[v for p in r for v in p] for r in rings]}
    return out


def write(c, layouts, counts_by: dict, widths_of, data_dir: Path) -> dict:
    """Write grid_cells.parquet and grids.json under ``data_dir``; return their paths and sizes."""
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    tbl = cells_table(layouts, counts_by, c.snapshot_date, widths_of)
    pq.write_table(tbl, data_dir / "grid_cells.parquet", compression="zstd")
    pack = map_pack(c, layouts, counts_by, widths_of)
    (data_dir / "grids.json").write_text(json.dumps(pack, separators=(",", ":")))
    return {"grid_cells.parquet": {"rows": tbl.num_rows, "bytes": (data_dir / "grid_cells.parquet").stat().st_size},
            "grids.json": {"bytes": (data_dir / "grids.json").stat().st_size,
                           "layers": [m["id"] for m in pack["meta"]["layers"]]}}


TABLE = "exp001_grid_cells"
VIEW = "v_grid_cells"
TABLE_DESCRIPTION = ("Experiment 001 grid overlays: every occupied cell of the overlapping 100, 10 and 3 mile "
                     "windows, the plain grids, native H3 cells and H3 k=1 neighbourhoods, with the number of "
                     "registered structures in it. Built by `fccasr density` from the gold snapshot; contiguous "
                     "US only. Source: FCC Antenna Structure Registration. CC BY 4.0.")


def bq_commands(parquet: Path, project: str, dataset: str = "fcc_asr") -> list[list[str]]:
    """Load ``grid_cells.parquet`` (replacing the table) and create a view with a GEOGRAPHY outline."""
    from ..bigquery import LOCATION
    table = f"{project}:{dataset}.{TABLE}"
    view_sql = (f"create or replace view `{project}.{dataset}.{VIEW}` "
                f"options (description = 'Experiment 001 grid cells with each outline as a GEOGRAPHY, "
                f"for Data Studio and GIS. Counts cover every registered structure in the contiguous US.') as "
                f"select * except (boundary_wkt), st_geogfromtext(boundary_wkt, make_valid => true) as boundary "
                f"from `{project}.{dataset}.{TABLE}`")
    return [
        ["bq", f"--project_id={project}", f"--location={LOCATION}", "load", "--source_format=PARQUET",
         "--replace", "--parquet_enable_list_inference", table, str(parquet)],
        ["bq", "update", "--description", TABLE_DESCRIPTION, table],
        ["bq", f"--project_id={project}", f"--location={LOCATION}", "query", "--use_legacy_sql=false", view_sql],
    ]


def latest_dir(density_root: Path) -> Path:
    dirs = sorted(p for p in Path(density_root).iterdir() if p.is_dir() and (p / "grid_cells.parquet").exists())
    if not dirs:
        raise FileNotFoundError(f"no grid_cells.parquet under {density_root}: run `fccasr density` first")
    return dirs[-1]
