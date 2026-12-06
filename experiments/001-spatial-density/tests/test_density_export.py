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
    sq = pack["meta"]["squares"]
    assert sq["frame"] == "geo" and sq["lon0"] == -96.0 and abs(sq["a_mi"] - 3963.19) < 0.01
    for m in pack["meta"]["layers"]:
        L = pack["layers"][m["id"]]
        assert L["n"] == sorted(L["n"], reverse=True) and L["n"][0] == m["max"]
        assert all(0 <= k < m["shown"] for k in L["top"]) and len(L["top"]) <= export.MAP_OUTLINE
        if m["family"] in ("overlap", "grid"):
            # north-up squares: row and column, no outline; every occupied cell under "cells"
            assert len(L["n"]) == len(L["i"]) == len(L["j"]) == m["shown"] <= 50 and "poly" not in L
            assert m["all"] and m["stride"] == (m["width"] / 2 if m["family"] == "overlap" else m["width"])
            full = pack["cells"][m["id"]]
            assert len(full["n"]) == m["cells"] and full["n"][:m["shown"]] == L["n"]
            assert full["i"][:m["shown"]] == L["i"] and full["j"][:m["shown"]] == L["j"]
        else:
            assert len(L["n"]) == len(L["poly"]) == m["shown"] <= 50 and "all" not in m
            assert all(len(f) % 2 == 0 and f[:2] == f[-2:] for f in L["poly"])
    assert sorted(pack["cells"]) == sorted(ids[:6])


def test_north_up_counts_match_the_drawn_cells(small):
    """Each square cell's count is the number of structures inside its outline."""
    import numpy as np
    c, layouts, counts_by = small
    for lay in layouts:
        if export.family(lay) not in ("overlap", "grid"):
            continue
        for key, n in counts_by[lay.name].items():
            s, w, nn, e = lay.bounds_latlng(key)
            inside = int(((c.lat >= s) & (c.lat < nn) & (c.lon >= w) & (c.lon < e)).sum())
            assert inside == n, (lay.name, key)
        total = sum(counts_by[lay.name].values())
        assert total == len(c) * (4 if lay.overlap else 1)
        # the outline's corners are the cell's bounds
        key = next(iter(counts_by[lay.name]))
        ring = export.outlines(lay, [key])[0]
        s, w, nn, e = lay.bounds_latlng(key)
        lons, lats = [p[0] for p in ring], [p[1] for p in ring]
        assert np.isclose(min(lons), w) and np.isclose(max(lons), e)
        assert np.isclose(min(lats), s) and np.isclose(max(lats), nn)


def test_plane_frame_still_packs_outlines(small):
    c, _, _ = small
    layouts = windows.square_layouts(frame="plane")
    _, counts_by = run.build_layouts(c, layouts)
    pack = export.map_pack(c, layouts, counts_by, run._layout_widths, top=20)
    assert "squares" not in pack["meta"] and pack["cells"] == {}
    assert all("poly" in L and "i" not in L for L in pack["layers"].values())


def test_write_and_bq_commands(small, tmp_path):
    c, layouts, counts_by = small
    info = export.write(c, layouts, counts_by, run._layout_widths, tmp_path / "density" / "2026-11-29")
    assert pq.read_table(tmp_path / "density" / "2026-11-29" / "grid_cells.parquet").num_rows == \
        info["grid_cells.parquet"]["rows"]
    assert export.latest_dir(tmp_path / "density").name == "2026-11-29"
    cmds = export.bq_commands(tmp_path / "x.parquet", "proj")
    assert cmds[0][-2:] == ["proj:fcc_wireless.exp001_grid_cells", str(tmp_path / "x.parquet")]
    assert "--replace" in cmds[0] and "--parquet_enable_list_inference" in cmds[0]
    assert "st_geogfromtext(boundary_wkt" in cmds[2][-1] and "`proj.fcc_wireless.v_grid_cells`" in cmds[2][-1]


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
    cells = {"grid_3mi": {"id": "grid_3mi", "n": [2, 1], "i": [0, 1], "j": [5, 5]}}
    site.write_site(tmp_path, towers, data.empty_beams(), grids=grids, grid_cells=cells)
    assert json.loads((tmp_path / "grids.json").read_text()) == grids
    assert json.loads((tmp_path / "grids" / "grid_3mi.json").read_text()) == cells["grid_3mi"]
    site.write_site(tmp_path, towers, data.empty_beams(), grids=grids)
    assert not (tmp_path / "grids").exists()
    site.write_site(tmp_path, towers, data.empty_beams())
    assert not (tmp_path / "grids.json").exists()
    assert "grids.json" in (tmp_path / "index.html").read_text()


def test_write_puts_every_cell_in_grids_folder(small, tmp_path):
    c, layouts, counts_by = small
    d = tmp_path / "density" / "2026-11-29"
    (d / "grids").mkdir(parents=True)
    (d / "grids" / "stale.json").write_text("{}")
    info = export.write(c, layouts, counts_by, run._layout_widths, d)
    pack = json.loads((d / "grids.json").read_text())
    assert "cells" not in pack
    all_cells = export.read_all_cells(d / "grids")
    assert sorted(all_cells) == sorted(info["grids/"]["layers"]) == sorted(lay.name for lay in windows.square_layouts())
    for m in pack["meta"]["layers"]:
        if m["id"] in all_cells:
            assert len(all_cells[m["id"]]["n"]) == m["cells"]


def test_grids_for_reads_all_cells(small, tmp_path, capsys):
    c, layouts, counts_by = small
    export.write(c, layouts, counts_by, run._layout_widths, tmp_path / "density" / "2026-11-29")

    class A:
        data = tmp_path
    grids, cells = cli._grids_for(A, {"meta": {"snapshot_date": "2026-11-29"}})
    assert grids["meta"]["squares"]["frame"] == "geo" and len(cells) == 6
    assert "all cells for 6 layers" in capsys.readouterr().out
    assert cli._grids_for(A, {"meta": {"snapshot_date": "2026-11-29", "synthetic": True}}) == (None, {})


def test_page_rebuilds_the_same_north_up_cells(small, tmp_path):
    """The map's JavaScript rebuilds square outlines from row and column; check it against Python."""
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    c, layouts, counts_by = small
    pack = export.map_pack(c, layouts, counts_by, run._layout_widths, top=30)
    page = (site.ASSETS / "index.html").read_text()
    js = page[page.index("function squareGeometry"):page.index("function buildCells")]
    cases, expect = [], []
    for lay in layouts:
        if export.family(lay) not in ("overlap", "grid"):
            continue
        m = next(x for x in pack["meta"]["layers"] if x["id"] == lay.name)
        L = pack["layers"][lay.name]
        for i, j in list(zip(L["i"], L["j"]))[:10]:
            cases.append({"width": m["width"], "stride": m["stride"], "i": i, "j": j})
            expect.append(lay.bounds_latlng(windows.pack(i, j)))
    script = tmp_path / "rings.js"
    script.write_text(js + f"""
SQ = squareGeometry({json.dumps(pack["meta"]["squares"])});
const out = {json.dumps(cases)}.map(c => {{ const m = {{width: c.width, stride: c.stride}}; const r = gridRing(m, c.i, c.j);
  return [r[0][1], r[0][0], r[2][1], r[2][0]]; }});
console.log(JSON.stringify(out));
""")
    got = json.loads(subprocess.run([node, "-e", "let SQ = null;\n" + script.read_text()], capture_output=True,
                                    text=True, check=True).stdout)
    assert len(got) == len(expect) > 0
    for g, e in zip(got, expect, strict=True):
        assert all(abs(a - b) < 1e-9 for a, b in zip(g, e)), (g, e)
