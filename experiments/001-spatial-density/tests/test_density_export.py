"""Grid exports: the BigQuery cell table, the map's grids.json, the bq commands and the site wiring."""

from __future__ import annotations

import json
import random

import pytest

pytest.importorskip("pyproj")
pytest.importorskip("h3")
pq = pytest.importorskip("pyarrow.parquet")

from fccasr import cli
from fccasr.density import corpus, export, h3cells, run, windows
from fccasr.render import data, site


@pytest.fixture(scope="module")
def small():
    rng = random.Random(3)
    rows = []
    for k, (la, lo) in enumerate([(40.71, -74.0), (34.05, -118.24), (41.88, -87.63)] * 70):
        rows.append({"registration_number": str(k), "latitude": la + rng.gauss(0, 0.3),
                     "longitude": lo + rng.gauss(0, 0.3), "state": "NY"})
    c = corpus.from_rows(rows, "2026-11-29", "test")
    layouts = windows.square_layouts() + h3cells.h3_layouts(windows.SCALES_MI)
    _, counts_by = run.build_layouts(c, layouts)
    return c, layouts, counts_by


def test_square_outlines_are_closed_and_contain_the_centre(small):
    _, layouts, counts_by = small
    lay = next(lay for lay in layouts if lay.name == "overlap_100mi")
    keys = list(counts_by[lay.name])[:5]
    rings = export.outlines(lay, keys, decimals=6)
    lat, lon = export.centers_latlng(lay, keys)
    for ring, la, lo in zip(rings, lat, lon, strict=True):
        assert ring[0] == ring[-1] and len(ring) == 4 * 8 + 1
        xs, ys = [p[0] for p in ring], [p[1] for p in ring]
        assert min(xs) < lo < max(xs) and min(ys) < la < max(ys)


def test_h3_outlines_closed(small):
    _, layouts, counts_by = small
    for lay in layouts:
        if export.family(lay) in ("h3", "h3_disk"):
            for ring in export.outlines(lay, list(counts_by[lay.name])[:3], decimals=6):
                assert ring[0] == ring[-1] and len(ring) >= 7


def test_cells_table_has_every_occupied_cell(small):
    c, layouts, counts_by = small
    t = export.cells_table(layouts, counts_by, c.snapshot_date, run._layout_widths)
    assert t.num_rows == sum(len(v) for v in counts_by.values())
    assert t.column_names == ["snapshot_date", "layout", "family", "width_mi", "for_widths_mi", "cell_key",
                              "structures", "rank", "center_lat", "center_lon", "area_mi2", "boundary_wkt"]
    d = [r for r in t.to_pylist() if r["layout"] == "grid_10mi"]
    assert sum(r["structures"] for r in d) == len(c)  # a plain grid counts each point once
    assert min(r["rank"] for r in d) == 1 and all(r["boundary_wkt"].startswith("POLYGON((") for r in d)
    top = max(d, key=lambda r: r["structures"])
    assert top["rank"] == 1 and top["for_widths_mi"] == [10.0]


def test_map_pack_shape(small):
    c, layouts, counts_by = small
    pack = export.map_pack(c, layouts, counts_by, run._layout_widths, top=50)
    ids = [m["id"] for m in pack["meta"]["layers"]]
    assert ids[:6] == [lay.name for lay in windows.square_layouts()]
    assert all(i.startswith("h3_r") for i in ids[6:]) and len(ids) == 9
    for m in pack["meta"]["layers"]:
        L = pack["layers"][m["id"]]
        assert len(L["n"]) == len(L["poly"]) == m["shown"] <= 50
        assert L["n"] == sorted(L["n"], reverse=True) and L["n"][0] == m["max"]
        assert all(0 <= k < m["shown"] for k in L["top"]) and len(L["top"]) <= export.MAP_OUTLINE
        assert all(len(f) % 2 == 0 and f[:2] == f[-2:] for f in L["poly"])


def test_write_and_bq_commands(small, tmp_path):
    c, layouts, counts_by = small
    info = export.write(c, layouts, counts_by, run._layout_widths, tmp_path / "density" / "2026-11-29")
    assert pq.read_table(tmp_path / "density" / "2026-11-29" / "grid_cells.parquet").num_rows == \
        info["grid_cells.parquet"]["rows"]
    assert export.latest_dir(tmp_path / "density").name == "2026-11-29"
    cmds = export.bq_commands(tmp_path / "x.parquet", "proj")
    assert cmds[0][-2:] == ["proj:fcc_asr.exp001_grid_cells", str(tmp_path / "x.parquet")]
    assert "--replace" in cmds[0] and "--parquet_enable_list_inference" in cmds[0]
    assert "st_geogfromtext(boundary_wkt" in cmds[2][-1] and "`proj.fcc_asr.v_grid_cells`" in cmds[2][-1]


def test_latest_dir_without_output(tmp_path):
    (tmp_path / "2026-11-29").mkdir()
    with pytest.raises(FileNotFoundError):
        export.latest_dir(tmp_path)


def test_density_bq_cli_prints(small, tmp_path, capsys):
    c, layouts, counts_by = small
    export.write(c, layouts, counts_by, run._layout_widths, tmp_path / "density" / "2026-11-29")
    cli.main(["--data", str(tmp_path), "density-bq", "--project", "proj"])
    out = capsys.readouterr().out
    assert "bq --project_id=proj" in out and "exp001_grid_cells" in out and "v_grid_cells" in out


def test_site_writes_and_removes_grids(tmp_path):
    towers = {"meta": {}, "reg": [], "lat": [], "lon": []}
    grids = {"meta": {"layers": []}, "layers": {}}
    site.write_site(tmp_path, towers, data.empty_beams(), grids=grids)
    assert json.loads((tmp_path / "grids.json").read_text()) == grids
    site.write_site(tmp_path, towers, data.empty_beams())
    assert not (tmp_path / "grids.json").exists()
    assert "grids.json" in (tmp_path / "index.html").read_text()
