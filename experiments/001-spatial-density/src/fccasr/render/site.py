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
TILE_DEG = 1  # beams are split into TILE_DEG x TILE_DEG degree tiles, keyed by their structure's position


def tile_key(lat: float, lon: float) -> str:
    return f"{math.floor(lat / TILE_DEG)}_{math.floor(lon / TILE_DEG)}"


def split_beams(beams: dict, towers: dict) -> tuple[dict, dict[str, dict]]:
    """An index the viewer loads up front, and one file per tile it fetches for the viewport.

    The index holds the service dictionary and, per structure, how many antennas and paths it
    has, so the counts, the transmitter filter and the colours work before any tile loads.
    Each antenna and path goes in the tile of the structure it belongs to (``tower``)."""
    n = len(towers["reg"])
    na, np_ = [0] * n, [0] * n
    tiles: dict[str, dict] = {}

    def put(kind: str, cols: dict, idx: int, t: int) -> None:
        key = tile_key(towers["lat"][t], towers["lon"][t])
        tile = tiles.setdefault(key, {"ant": {k: [] for k in beams["ant"]},
                                      "path": {k: [] for k in beams["path"]}})
        for k, v in cols.items():
            tile[kind][k].append(v[idx])

    for i, t in enumerate(beams["ant"]["tower"]):
        if t >= 0:
            na[t] += 1
            put("ant", beams["ant"], i, t)
    for i, t in enumerate(beams["path"].get("tower", [])):
        if t >= 0:
            np_[t] += 1
            put("path", beams["path"], i, t)
    index = {"meta": {**beams.get("meta", {}), "tile_deg": TILE_DEG,
                      "antennas": sum(na), "paths": sum(np_)},
             "dict": beams["dict"], "na": na, "np": np_, "tiles": sorted(tiles)}
    return index, tiles


def write_site(out_dir: Path, towers: dict, beams: dict, canonical: str | None = None,
               grids: dict | None = None) -> list[Path]:
    """``canonical`` is the page's public address, for search engines; omit it for local use.

    ``grids`` is the density grid layer from ``fccasr density`` (``grids.json``); without it the
    page offers no grid layer, and any grids.json left from an earlier render is removed.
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
    index, tiles = split_beams(beams, towers)
    bdir = out_dir / "beams"
    if bdir.exists():
        shutil.rmtree(bdir)
    (bdir / "t").mkdir(parents=True)
    dump(bdir / "index.json", index)
    written.append(bdir / "index.json")
    for key, tile in tiles.items():
        dump(bdir / "t" / f"{key}.json", tile)
        written.append(bdir / "t" / f"{key}.json")
    (out_dir / "beams.json").unlink(missing_ok=True)  # the old single file, from an earlier render
    if grids is None:
        (out_dir / "grids.json").unlink(missing_ok=True)  # left from an earlier render
    else:
        dump(out_dir / "grids.json", grids)
        written.append(out_dir / "grids.json")
    return written


def serve(out_dir: Path, port: int = 8001) -> None:
    """Browsers refuse fetch() from file:// pages, so serve the folder over HTTP."""
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(out_dir))
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as httpd:
        print(f"Serving {out_dir} at http://127.0.0.1:{port}/ (Ctrl+C to stop)")
        httpd.serve_forever()
