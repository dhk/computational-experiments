"""Write the viewer and its data files into one folder, ready to open or publish."""

from __future__ import annotations

import functools
import html
import http.server
import json
import math
import shutil
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / "assets"
STATIC = ("index.html", "us-states-10m.json", "NOTICE.md")
TILE_DEG = 1  # beams are split into TILE_DEG x TILE_DEG degree tiles, keyed by their structure's or site's position


def tile_key(lat: float, lon: float) -> str:
    return f"{math.floor(lat / TILE_DEG)}_{math.floor(lon / TILE_DEG)}"


def split_beams(beams: dict, towers: dict) -> tuple[dict, dict[str, dict], dict[str, dict]]:
    """An index the viewer loads up front, one file per tile of structure beams, and one file per
    tile of licence sites (positions filed on a licence that cites no ASR structure).

    The index holds the service dictionary and, per structure, how many antennas and paths it
    has, so the counts, the transmitter filter and the colours work before any tile loads. Each
    structure's antennas and paths go in the tile of that structure (``tower``). Site rows go in
    the tile of their site, in separate files, so a viewer that leaves sites off never fetches
    them; the index carries, per site tile, the site, antenna and path counts and the sites'
    mean position, for the zoomed-out counts."""
    n = len(towers["reg"])
    na, np_ = [0] * n, [0] * n
    tiles: dict[str, dict] = {}
    site_tiles: dict[str, dict] = {}
    sites = beams.get("sites") or {"lat": [], "lon": []}
    local: dict[int, tuple[str, int]] = {}  # global site index -> (tile key, index within that tile)
    a_cols = [k for k in beams["ant"] if k != "site"]
    p_cols = [k for k in beams["path"] if k != "site"]
    # A site row sits at its site's position, so it does not repeat it; gain and ERP are not drawn.
    s_a_cols = [k for k in a_cols if k not in ("tower", "lat", "lon", "gain", "erp")]
    s_p_cols = [k for k in p_cols if k not in ("tower", "lat0", "lon0")]

    def put(kind: str, cols: list[str], idx: int, t: int) -> None:
        key = tile_key(towers["lat"][t], towers["lon"][t])
        tile = tiles.setdefault(key, {"ant": {k: [] for k in a_cols}, "path": {k: [] for k in p_cols}})
        for k in cols:
            tile[kind][k].append(beams[kind][k][idx])

    def site_slot(s: int) -> tuple[dict, int]:
        if s not in local:
            key = tile_key(sites["lat"][s], sites["lon"][s])
            tile = site_tiles.setdefault(key, {"sites": {"lat": [], "lon": []},
                                               "ant": {"site": [], **{k: [] for k in s_a_cols}},
                                               "path": {"site": [], **{k: [] for k in s_p_cols}}})
            local[s] = (key, len(tile["sites"]["lat"]))
            tile["sites"]["lat"].append(sites["lat"][s])
            tile["sites"]["lon"].append(sites["lon"][s])
        key, j = local[s]
        return site_tiles[key], j

    def put_site(kind: str, cols: list[str], idx: int, s: int) -> None:
        tile, j = site_slot(s)
        tile[kind]["site"].append(j)
        for k in cols:
            tile[kind][k].append(beams[kind][k][idx])

    a_site = beams["ant"].get("site") or [-1] * len(beams["ant"]["tower"])
    p_site = beams["path"].get("site") or [-1] * len(beams["path"].get("tower", []))
    for i, t in enumerate(beams["ant"]["tower"]):
        if t >= 0:
            na[t] += 1
            put("ant", a_cols, i, t)
        elif a_site[i] >= 0:
            put_site("ant", s_a_cols, i, a_site[i])
    for i, t in enumerate(beams["path"].get("tower", [])):
        if t >= 0:
            np_[t] += 1
            put("path", p_cols, i, t)
        elif p_site[i] >= 0:
            put_site("path", s_p_cols, i, p_site[i])
    summary = {}
    for key, tile in site_tiles.items():
        la, lo = tile["sites"]["lat"], tile["sites"]["lon"]
        summary[key] = [len(la), len(tile["ant"]["site"]), len(tile["path"]["site"]),
                        round(sum(la) / len(la), 4), round(sum(lo) / len(lo), 4)]
    index = {"meta": {**beams.get("meta", {}), "tile_deg": TILE_DEG,
                      "antennas": sum(na), "paths": sum(np_), "sites": len(local),
                      "site_antennas": sum(v[1] for v in summary.values()),
                      "site_paths": sum(v[2] for v in summary.values())},
             "dict": beams["dict"], "na": na, "np": np_, "tiles": sorted(tiles), "site_tiles": summary}
    return index, tiles, site_tiles


def write_site(out_dir: Path, towers: dict, beams: dict, canonical: str | None = None,
               grids: dict | None = None, grid_cells: dict | None = None) -> list[Path]:
    """``canonical`` is the page's public address, for search engines; omit it for local use.

    ``grids`` is the density grid layer from ``fccasr density`` (``grids.json``); without it the
    page offers no grid layer, and any grids.json left from an earlier render is removed.
    ``grid_cells`` maps a layer id to every occupied cell of it, written to ``grids/<id>.json`` for
    the page's all-cells view.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name in STATIC:
        if name == "index.html":
            page = (ASSETS / name).read_text(encoding="utf-8")
            tag = ""
            if canonical:
                u = html.escape(canonical, quote=True)
                tag = f'<link rel="canonical" href="{u}">\n<meta property="og:url" content="{u}">'
            (out_dir / name).write_text(page.replace("<!--canonical-->", tag), encoding="utf-8")
        else:
            shutil.copyfile(ASSETS / name, out_dir / name)
        written.append(out_dir / name)
    dump = lambda p, payload: p.write_text(json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
                                           encoding="utf-8")
    dump(out_dir / "towers.json", towers)
    written.append(out_dir / "towers.json")
    index, tiles, site_tiles = split_beams(beams, towers)
    bdir = out_dir / "beams"
    if bdir.exists():
        shutil.rmtree(bdir)
    (bdir / "t").mkdir(parents=True)
    (bdir / "s").mkdir()
    dump(bdir / "index.json", index)
    written.append(bdir / "index.json")
    for key, tile in tiles.items():
        dump(bdir / "t" / f"{key}.json", tile)
        written.append(bdir / "t" / f"{key}.json")
    for key, tile in site_tiles.items():
        dump(bdir / "s" / f"{key}.json", tile)
        written.append(bdir / "s" / f"{key}.json")
    (out_dir / "beams.json").unlink(missing_ok=True)  # the old single file, from an earlier render
    gdir = out_dir / "grids"
    if gdir.exists():
        shutil.rmtree(gdir)  # left from an earlier render
    if grids is None:
        (out_dir / "grids.json").unlink(missing_ok=True)  # left from an earlier render
    else:
        dump(out_dir / "grids.json", grids)
        written.append(out_dir / "grids.json")
        if grid_cells:
            gdir.mkdir()
            for name, payload in grid_cells.items():
                dump(gdir / f"{name}.json", payload)
                written.append(gdir / f"{name}.json")
    return written


def serve(out_dir: Path, port: int = 8001) -> None:
    """Browsers refuse fetch() from file:// pages, so serve the folder over HTTP."""
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(out_dir))
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as httpd:
        print(f"Serving {out_dir} at http://127.0.0.1:{port}/ (Ctrl+C to stop)")
        httpd.serve_forever()
