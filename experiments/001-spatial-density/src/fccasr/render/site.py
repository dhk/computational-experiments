"""Write the viewer and its data files into one folder, ready to open or publish."""

from __future__ import annotations

import functools
import html
import http.server
import json
import math
import shutil
from pathlib import Path

from ..bigquery import DATASETS, DEFAULT_PROJECT
from . import version as version_mod

ASSETS = Path(__file__).resolve().parent / "assets"
# The page and everything it loads come from the site itself: no CDN or font service on first load.
VENDOR = ("deck.gl-9.4.1.min.js", "topojson-client-3.1.0.min.js", "dm-mono-latin-400-normal.woff2")
STATIC = ("index.html", "us-states-10m.json", "NOTICE.md", *VENDOR)
TILE_DEG = 1  # beams are split into TILE_DEG x TILE_DEG degree tiles, keyed by their structure's or site's position
OVERVIEW_DEG = 0.5  # cell size of overview.json, the counts the page draws before towers.json arrives
# The statuses the page shows by default; the overview counts only these, so it matches the first view.
DEFAULT_STATUSES = ("Constructed", "Granted")
HF_REPO = "davehk/fcc-wireless-towers-and-links"  # planned Hugging Face copy of gold; not uploaded yet


def _bq_console(dataset: str) -> str:
    return f"https://console.cloud.google.com/bigquery?p={DEFAULT_PROJECT}&d={dataset}&page=dataset"


# Where the data can be queried, for the page's Data tab. Bronze and raw hold contact details and are
# never listed. ``status`` is "public" (readable by anyone signed in to Google) or "pending" (planned,
# not published yet; the page shows no link).
DATASET_POINTERS = (
    {"kind": "BigQuery", "label": "Gold: star schema and map views", "id": f"{DEFAULT_PROJECT}.{DATASETS['gold']}",
     "url": _bq_console(DATASETS["gold"]), "status": "public"},
    {"kind": "BigQuery", "label": "Silver: cleaned history, one row per version",
     "id": f"{DEFAULT_PROJECT}.{DATASETS['silver']}", "url": _bq_console(DATASETS["silver"]), "status": "public"},
    {"kind": "Hugging Face", "label": "Towers and links as Parquet files", "id": HF_REPO, "url": None, "status": "pending"},
)
EXAMPLE_SQL = (f"select structure_type_label, count(*) as structures\n"
               f"from `{DEFAULT_PROJECT}.{DATASETS['gold']}.v_tower_map`\n"
               f"group by 1 order by structures desc")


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


def overview(towers: dict, index: dict, grids: dict | None = None) -> dict:
    """Counts of structures per OVERVIEW_DEG cell at their mean position, for the first draw.

    The page draws these as soon as they arrive, while the much larger towers.json loads behind
    them. Only structures with a default status are counted, so the numbers match the first view;
    ``rad`` counts those with licensed transmitters. The file also carries what the page needs
    before towers.json: the snapshot, the density grid layers on offer (their cells load only when
    one is picked) and where the data can be queried."""
    want = {i for i, v in enumerate(towers.get("dict", {}).get("status", [])) if v in DEFAULT_STATUSES}
    na = index.get("na") or []
    cells: dict[tuple[int, int], list] = {}
    for i, st in enumerate(towers.get("st", [])):
        if st not in want:
            continue
        lat, lon = towers["lat"][i], towers["lon"][i]
        c = cells.setdefault((math.floor(lat / OVERVIEW_DEG), math.floor(lon / OVERVIEW_DEG)), [0, 0, 0.0, 0.0])
        c[0] += 1
        c[1] += 1 if i < len(na) and na[i] > 0 else 0
        c[2] += lat
        c[3] += lon
    keys = sorted(cells)
    m = towers.get("meta", {})
    layers = (grids or {}).get("meta", {}).get("layers") or []
    return {
        "meta": {"count": len(towers["reg"]), "shown": sum(c[0] for c in cells.values()),
                 "statuses": list(DEFAULT_STATUSES), "cell_deg": OVERVIEW_DEG,
                 "snapshot_date": m.get("snapshot_date"), "synthetic": m.get("synthetic", False),
                 "antennas": index.get("meta", {}).get("antennas", 0),
                 "grids": [{"id": g["id"], "label": g["label"]} for g in layers],
                 "datasets": [dict(d) for d in DATASET_POINTERS], "example_sql": EXAMPLE_SQL},
        "n": [cells[k][0] for k in keys],
        "rad": [cells[k][1] for k in keys],
        "lat": [round(cells[k][2] / cells[k][0], 2) for k in keys],
        "lon": [round(cells[k][3] / cells[k][0], 2) for k in keys],
    }


# The other pages of fcc-wireless.dhk.io, linked from the map's top bar when the map is the site's home
# page (``render --site-links``). The site's own menu is site/server/app/menu.php: keep the two alike.
SITE_LINKS = [("Search", "/search/"), ("States", "/states/"), ("For agents", "/for-agents/"),
              ("Access", "/access/")]


def write_site(out_dir: Path, towers: dict, beams: dict, canonical: str | None = None,
               grids: dict | None = None, grid_cells: dict | None = None,
               version: dict | None = None, site_links: list[tuple[str, str]] | None = None) -> list[Path]:
    """``canonical`` is the page's public address, for search engines; omit it for local use.

    ``site_links`` are (label, address) pairs put in the map's top bar, for when the map is the home
    page of a site with other pages (fcc-wireless.dhk.io: ``SITE_LINKS``).

    ``version`` holds the extra arguments of ``version.build`` (``data_root``, ``uls_snapshot``,
    ``code``); ``version.json`` is written either way, from what the payloads carry.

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
            links = "".join(f'<a class="toplink" href="{html.escape(h, quote=True)}">{html.escape(t)}</a>'
                            for t, h in (site_links or []))
            page = page.replace("<!--canonical-->", tag).replace("<!--site-links-->", links)
            (out_dir / name).write_text(page, encoding="utf-8")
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
    dump(out_dir / "overview.json", overview(towers, index, grids))
    written.append(out_dir / "overview.json")
    (out_dir / "version.json").write_text(
        json.dumps(version_mod.build(towers, beams, index=index, grids=grids, **(version or {})), indent=1) + "\n",
        encoding="utf-8")
    written.append(out_dir / "version.json")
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
