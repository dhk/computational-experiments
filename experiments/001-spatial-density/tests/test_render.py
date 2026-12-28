"""Renderer: gold export, packing, the synthetic demo, wedge geometry and the BigQuery view."""

import json
import math
import re
import shutil
import subprocess
from datetime import UTC, date
from pathlib import Path

import pytest

from fccasr import sample
from fccasr.render import data, demo, site, views
from fccasr.schema import structure_type_label


@pytest.fixture
def gold(built):
    return built / "gold"


def test_towers_from_parquet_latest_snapshot(gold):
    tbl = data.towers_from_parquet(gold)
    rows = tbl.to_pylist()
    assert rows, "sample gold should yield structures"
    assert {r["snapshot_date"] for r in rows} == {max(sample.SNAPSHOTS)}
    assert {"registration_number", "latitude", "longitude", "owner", "status", "structure_type",
            "state", "height_agl_m"} <= set(tbl.column_names)
    # Only gold columns: no contact details can reach a page.
    assert not {"phone", "fax", "street_address", "internet_address"} & set(tbl.column_names)


def test_towers_from_parquet_named_snapshot(gold):
    first = min(sample.SNAPSHOTS)
    rows = data.towers_from_parquet(gold, first).to_pylist()
    assert {r["snapshot_date"] for r in rows} == {first}


def test_pack_is_columnar_and_consistent(gold):
    packed = data.pack_towers(data.towers_from_parquet(gold), date(2026, 11, 29), "test")
    n = packed["meta"]["count"]
    for key in ("reg", "lat", "lon", "h", "o", "s", "t", "st"):
        assert len(packed[key]) == n
    for key, col in (("owner", "o"), ("state", "s"), ("type", "t"), ("status", "st")):
        assert max(packed[col]) < len(packed["dict"][key])
    assert packed["meta"]["snapshot_date"] == "2026-11-29"
    assert "CC BY 4.0" in packed["meta"]["credit"]
    d = packed["dict"]
    assert len(d["type_group"]) == len(d["type"]) and max(d["type_group"]) < len(d["group"])


def test_dictionary_most_frequent_first():
    order, idx = data._dict_encode(["b", "a", "b", "c", "b", "a"])
    assert order == ["b", "a", "c"]
    assert [order[i] for i in idx] == ["b", "a", "b", "c", "b", "a"]


def test_structure_type_labels():
    assert structure_type_label("MTOWER") == "Monopole"
    # FCC codes: "3TA2" is the second tower of a three-tower array; the position is optional.
    assert structure_type_label("3TA2") == "Antenna tower array"
    assert structure_type_label("4TA") == "Antenna tower array"
    assert structure_type_label("3GTA1") == "Guyed tower array"
    assert structure_type_label("12MTA10") == "Monopole array"
    assert structure_type_label("3TANK") == "Multiple structures"
    assert structure_type_label("2TOWER") == "Multiple structures"
    assert structure_type_label(None) == "Unknown"


def test_structure_groups_cover_every_label():
    from fccasr.schema import STRUCTURE_GROUPS, STRUCTURE_TYPES, structure_group
    assert structure_group("Monopole") == "Towers"
    assert structure_group("Lattice tower array") == "Tower arrays"
    assert structure_group("Building with antenna on top") == "On buildings"
    assert structure_group("Utility pole or tower") == "Poles and masts"
    assert structure_group("Other (XYZ)") == "Other structures"
    assert structure_group("Unknown") == "Unknown"
    assert all(structure_group(v) in STRUCTURE_GROUPS for v in STRUCTURE_TYPES.values())


def test_wedge_geometry():
    pts = data.wedge(40.0, -100.0, azimuth=90.0, beamwidth=60.0, length_km=10.0)
    assert pts[0] == pts[-1] == (-100.0, 40.0)
    mid = pts[1 + 4]  # centre of the arc, due east
    assert mid[0] > -100.0 and abs(mid[1] - 40.0) < 0.01
    # Every arc point sits 10 km from the apex (haversine).
    for lon, lat in pts[1:-1]:
        p1, p2 = math.radians(40.0), math.radians(lat)
        a = (math.sin((p2 - p1) / 2) ** 2
             + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon + 100.0) / 2) ** 2)
        assert abs(2 * 6371.0088 * math.asin(math.sqrt(a)) - 10.0) < 1e-6


def test_demo_is_marked_synthetic_and_deterministic():
    t1 = data.pack_towers(demo.towers(2000, seed=3), demo.DEMO_SNAPSHOT, "synthetic", synthetic=True)
    t2 = data.pack_towers(demo.towers(2000, seed=3), demo.DEMO_SNAPSHOT, "synthetic", synthetic=True)
    assert t1["lat"] == t2["lat"] and t1["meta"]["synthetic"] is True
    assert all(o.startswith("Sample Owner") for o in t1["dict"]["owner"])
    b = demo.beams(t1)
    assert b["meta"]["synthetic"] is True
    n = len(b["ant"]["az"])
    assert n and all(len(v) == n for v in b["ant"].values())
    assert all(0 <= t < t1["meta"]["count"] or s >= 0 for t, s in zip(b["ant"]["tower"], b["ant"]["site"]))
    assert b["meta"]["sites"] == len(b["sites"]["lat"]) > 0
    m = len(b["path"]["lat0"])
    assert all(len(v) == m for v in b["path"].values())


def test_write_site(tmp_path, gold):
    towers = data.pack_towers(data.towers_from_parquet(gold), None, "test")
    paths = site.write_site(tmp_path / "site", towers, data.empty_beams())
    names = {str(p.relative_to(tmp_path / "site")) for p in paths}
    assert names == {"index.html", "us-states-10m.json", "NOTICE.md", "towers.json", "beams/index.json",
                     "overview.json", "version.json", *site.VENDOR}
    html = (tmp_path / "site" / "index.html").read_text()
    assert "towers.json" in html and "overview.json" in html
    # everything the page needs on first load comes from the site itself
    assert '<script src="deck.gl-9.4.1.min.js">' in html and '<script src="topojson-client-3.1.0.min.js">' in html
    assert "unpkg.com" not in html and "fonts.googleapis.com" not in html and "fonts.gstatic.com" not in html
    assert (tmp_path / "site" / "deck.gl-9.4.1.min.js").stat().st_size > 1_000_000
    assert json.loads((tmp_path / "site" / "towers.json").read_text())["meta"]["count"] == towers["meta"]["count"]
    assert json.loads((tmp_path / "site" / "us-states-10m.json").read_text())["type"] == "Topology"


def test_tower_map_view_sql():
    sql = views.tower_map_view_sql("proj", "fcc_wireless")
    assert "create or replace view `proj.fcc_wireless.v_tower_map`" in sql
    assert "st_geogpoint(t.longitude, t.latitude)" in sql
    assert "fcc_wireless_bronze" not in sql and "bronze" not in sql.lower()
    assert "(select max(snapshot_date) from `proj.fcc_wireless.fact_registration_snapshot`)" in sql
    assert views.view_commands("proj")[0][:3] == ["bq", "--project_id=proj", "--location=US"]


def test_write_site_canonical_and_no_build_line(tmp_path, gold):
    towers = data.pack_towers(data.towers_from_parquet(gold), None, "test")
    site.write_site(tmp_path / "a", towers, data.empty_beams())
    plain = (tmp_path / "a" / "index.html").read_text()
    assert "<!--canonical-->" not in plain and 'rel="canonical"' not in plain
    site.write_site(tmp_path / "b", towers, data.empty_beams(), canonical="https://fcc-wireless.dhk.io/")
    page = (tmp_path / "b" / "index.html").read_text()
    assert '<link rel="canonical" href="https://fcc-wireless.dhk.io/">' in page
    assert "generated_at" not in page and "m.source" not in page  # the build line is gone
    assert "https://www.dhk.io/" in page  # footer back to dhk.io


def test_publish_builds_pages_and_pushes_one_commit(tmp_path, gold):
    import subprocess

    from fccasr.render import publish
    towers = data.pack_towers(data.towers_from_parquet(gold), None, "test")
    site.write_site(tmp_path / "site", towers, data.empty_beams())
    files = publish.build_pages(tmp_path / "site", tmp_path / "pages", "fcc-wireless.dhk.io")
    names = {n for n, _ in files}
    assert {"index.html", "towers.json", "CNAME", ".nojekyll"} <= names
    assert (tmp_path / "pages" / "CNAME").read_text() == "fcc-wireless.dhk.io\n"
    assert publish.check_sizes(files) == ([], [])
    assert publish.check_sizes([("big.json", 101 * 1024 * 1024)])[0]

    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(remote)], check=True)
    for k, v in (("user.name", "Test"), ("user.email", "test@example.com")):
        subprocess.run(["git", "-C", str(repo), "config", k, v], check=True)
    for _ in range(2):  # a second publish replaces the first rather than stacking on it
        publish.push(tmp_path / "pages", repo, "Publish", execute=True)
    log = subprocess.run(["git", "--git-dir", str(remote), "log", "--format=%s", "gh-pages"],
                         check=True, capture_output=True, text=True).stdout.split()
    assert log == ["Publish"]
    tree = subprocess.run(["git", "--git-dir", str(remote), "ls-tree", "--name-only", "gh-pages"],
                          check=True, capture_output=True, text=True).stdout.split()
    assert "CNAME" in tree and "index.html" in tree


def test_background_map_defaults_to_streets_with_attribution(tmp_path, gold):
    towers = data.pack_towers(data.towers_from_parquet(gold), None, "test")
    site.write_site(tmp_path / "site", towers, data.empty_beams())
    html = (tmp_path / "site" / "index.html").read_text()
    # DHK, 2026-12-06: Streets (OpenStreetMap) on by default; None stays available and loads no tiles
    assert '<select id="bg"><option value="">None</option><option value="streets" selected>' in html
    assert "const DEFAULT_BG = 'streets';" in html
    assert "tile.openstreetmap.org" in html and "USGSShadedReliefOnly" in html
    # OSM's tile policy: attribution on the map from the first paint, not behind a toggle
    assert '<div id="bgAttrib">© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors</div>' in html
    # and no Referrer-Policy that would stop browsers sending the Referer the policy asks for
    assert 'name="referrer"' not in html.lower() and "referrerpolicy" not in html.lower()


def test_tour_steps_name_elements_on_the_page_and_reopen_from_the_page(tmp_path, gold):
    towers = data.pack_towers(data.towers_from_parquet(gold), None, "test")
    site.write_site(tmp_path / "site", towers, data.empty_beams())
    html = (tmp_path / "site" / "index.html").read_text()
    tour = html[html.index("const TOUR = ["):html.index("];", html.index("const TOUR = ["))]
    targets = re.findall(r"target: '([\w-]+)'", tour)
    tabs = set(re.findall(r"tab: '(\w+)'", tour))
    assert len(targets) >= 10
    missing = [t for t in targets if f'id="{t}"' not in html]
    assert not missing, missing
    assert tabs == {"filters", "layers", "data"}
    assert all(f'id="tab-{t}"' in html for t in tabs)
    # every panel tab and every layer control is covered
    for t in ("addrForm", "lassoBtn", "owner", "showWedges", "gridBox", "bg", "datasets", "legend", "map"):
        assert t in targets, t
    # re-openable from the top bar and from About; remembered once dismissed; a shared link skips it
    assert 'id="tourBtn"' in html and 'id="aboutTour"' in html
    assert "localStorage.setItem(TOUR_KEY, 'done')" in html
    assert "if (firstLook && !tourSeen()) openTour(" in html


def test_tour_placement_and_background_default_in_node():
    check = Path(__file__).parent / "js" / "tour_check.mjs"
    run = subprocess.run(["node", str(check), str(site.ASSETS / "index.html")], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "FAIL" not in run.stdout


def test_beams_split_into_tiles_by_structure(tmp_path):
    t = demo.towers(n=400)
    towers = data.pack_towers(t, demo.DEMO_SNAPSHOT, "demo", synthetic=True)
    beams = demo.beams(towers)
    site.write_site(tmp_path, towers, beams)
    index = json.loads((tmp_path / "beams" / "index.json").read_text())
    assert len(index["na"]) == len(towers["reg"]) == len(index["np"])
    assert index["meta"]["antennas"] == sum(t >= 0 for t in beams["ant"]["tower"])
    seen_a = seen_p = 0
    for key in index["tiles"]:
        tile = json.loads((tmp_path / "beams" / "t" / f"{key}.json").read_text())
        for kind in ("ant", "path"):
            cols = tile[kind]
            assert len({len(v) for v in cols.values()}) == 1
            for tw in cols["tower"]:
                assert site.tile_key(towers["lat"][tw], towers["lon"][tw]) == key
        seen_a += len(tile["ant"]["tower"])
        seen_p += len(tile["path"]["tower"])
    assert seen_a == sum(index["na"]) and seen_p == sum(index["np"])
    assert not (tmp_path / "beams.json").exists()


def test_licence_sites_go_in_their_own_tiles(tmp_path):
    t = demo.towers(n=400)
    towers = data.pack_towers(t, demo.DEMO_SNAPSHOT, "demo", synthetic=True)
    beams = demo.beams(towers)
    site.write_site(tmp_path, towers, beams)
    index = json.loads((tmp_path / "beams" / "index.json").read_text())
    summary = index["site_tiles"]
    assert summary and index["meta"]["sites"] == len(beams["sites"]["lat"]) == sum(v[0] for v in summary.values())
    assert index["meta"]["site_antennas"] == sum(t < 0 for t in beams["ant"]["tower"])
    assert index["meta"]["site_paths"] == sum(t < 0 for t in beams["path"]["tower"]) > 0
    for key, (n_sites, n_ant, n_path, mlat, mlon) in summary.items():
        tile = json.loads((tmp_path / "beams" / "s" / f"{key}.json").read_text())
        S = tile["sites"]
        assert len(S["lat"]) == n_sites and len(tile["ant"]["site"]) == n_ant and len(tile["path"]["site"]) == n_path
        assert all(site.tile_key(la, lo) == key for la, lo in zip(S["lat"], S["lon"]))
        assert all(0 <= j < n_sites for j in tile["ant"]["site"] + tile["path"]["site"])
        # site rows take their position from their site, so they carry none of their own
        assert not {"lat", "lon", "tower"} & set(tile["ant"]) and not {"lat0", "lon0"} & set(tile["path"])
        assert site.tile_key(mlat, mlon) == key
    # structure tiles carry no site rows
    for key in index["tiles"]:
        tile = json.loads((tmp_path / "beams" / "t" / f"{key}.json").read_text())
        assert "site" not in tile["ant"] and all(tw >= 0 for tw in tile["ant"]["tower"])


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_licence_sites_follow_the_search_ring_and_drawn_area(tmp_path):
    """#32: the page's own site functions, run in node over a demo render, count the same sites
    inside a ring, an area, both, neither and an empty ring as a brute-force count does."""
    towers = data.pack_towers(demo.towers(n=4000), demo.DEMO_SNAPSHOT, "demo", synthetic=True)
    site.write_site(tmp_path, towers, demo.beams(towers))
    check = Path(__file__).parent / "js" / "site_geo_check.mjs"
    run = subprocess.run(["node", str(check), str(site.ASSETS / "index.html"), str(tmp_path)],
                         capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
    counts = json.loads(run.stdout)
    assert counts["empty_ring"]["brute"] == 0 < counts["ring"]["brute"] < counts["cleared"]["brute"]


def test_page_is_renamed_and_says_it_is_independent(tmp_path, gold):
    towers = data.pack_towers(data.towers_from_parquet(gold), None, "test")
    site.write_site(tmp_path / "site", towers, data.empty_beams())
    html = (tmp_path / "site" / "index.html").read_text()
    assert "<title>FCC Public Data: towers and microwave links</title>" in html
    assert "Independent project, not affiliated with the FCC." in html
    assert 'id="tab-layers"' in html and 'id="tab-filters"' in html and 'id="tab-data"' in html


def test_overview_counts_default_statuses_and_lists_public_datasets():
    t = demo.towers(n=400)
    towers = data.pack_towers(t, demo.DEMO_SNAPSHOT, "demo", synthetic=True)
    index, _, _ = site.split_beams(demo.beams(towers), towers)
    grids = {"meta": {"layers": [{"id": "grid_10mi", "label": "10-mile squares", "max": 9}]}, "layers": {}}
    ov = site.overview(towers, index, grids)
    st = towers["dict"]["status"]
    want = sum(1 for s in towers["st"] if st[s] in site.DEFAULT_STATUSES)
    assert 0 < want < towers["meta"]["count"]
    assert sum(ov["n"]) == ov["meta"]["shown"] == want
    assert ov["meta"]["count"] == towers["meta"]["count"]
    assert len(ov["n"]) == len(ov["rad"]) == len(ov["lat"]) == len(ov["lon"])
    assert all(0 <= r <= n for r, n in zip(ov["rad"], ov["n"]))
    rad = sum(1 for i, s in enumerate(towers["st"]) if st[s] in site.DEFAULT_STATUSES and index["na"][i] > 0)
    assert sum(ov["rad"]) == rad
    assert ov["meta"]["grids"] == [{"id": "grid_10mi", "label": "10-mile squares"}]
    ids = {d["id"]: d for d in ov["meta"]["datasets"]}
    assert ids["computational-experiments.fcc_wireless"]["status"] == "public"
    assert ids["computational-experiments.fcc_wireless_silver"]["status"] == "public"
    hf = ids[site.HF_REPO]
    assert site.HF_REPO == "davehk/fcc-wireless-towers-and-links"
    assert hf["status"] == "pending" and hf["url"] is None
    assert not any("bronze" in d["id"] or "bronze" in (d["url"] or "") for d in ov["meta"]["datasets"])
    assert "fcc_wireless.v_tower_map" in ov["meta"]["example_sql"]


def _real_payloads():
    towers = {"meta": {"snapshot_date": "2026-11-29", "source": "ASR gold Parquet", "synthetic": False, "count": 2},
              "reg": [1, 2]}
    beams = {"meta": {"source": "ULS gold Parquet", "synthetic": False},
             "ant": {"tower": [0, 0, -1]}, "path": {"tower": [1]}, "sites": {"lat": [40.0], "lon": [-100.0]}}
    return towers, beams


def test_version_reads_download_times_and_flags_mixed_snapshots(tmp_path):
    """#33: download time is the last retrieved_at in the raw manifest; a ULS week other than the
    ASR week is flagged, and the counts come from the payloads."""
    from datetime import datetime

    from fccasr.render import version
    snap = tmp_path / "raw" / "2026-11-29"
    snap.mkdir(parents=True)
    (snap / "manifest.json").write_text(json.dumps({"files": {
        "reg": {"retrieved_at": "2026-11-30T03:00:00+00:00"}, "app": {"retrieved_at": "2026-11-30T03:05:00+00:00"},
        "det": {"retrieved_at": None}}}))
    towers, beams = _real_payloads()
    v = version.build(towers, beams, grids={"meta": {"snapshot_date": "2026-11-29"}}, data_root=tmp_path,
                      uls_snapshot=date(2026, 11, 22), code={"short": "a1b2c3d", "dirty": False},
                      now=datetime(2026, 12, 6, tzinfo=UTC))
    assert v["data"]["asr"] == {"snapshot_date": "2026-11-29", "source": "ASR gold Parquet",
                                "downloaded_at": "2026-11-30T03:05:00+00:00"}
    assert v["data"]["uls"]["snapshot_date"] == "2026-11-22" and v["data"]["uls"]["downloaded_at"] is None
    assert v["data"]["same_snapshot"] is False and v["data"]["grid"] == {"snapshot_date": "2026-11-29"}
    assert v["counts"] == {"structures": 2, "antennas": 2, "paths": 1, "sites": 1}
    assert v["rendered_at"] == "2026-12-06T00:00:00+00:00" and v["stale_after_days"] == 14
    assert version.tag(v) == "2026-11-29 · a1b2c3d"
    text = "\n".join(version.lines(v))
    assert "ASR snapshot 2026-11-29, downloaded 2026-11-30T03:05:00+00:00" in text
    assert "warning: ASR and ULS snapshots differ" in text
    # #74: the ULS week has no download time, so its line says nothing about one
    assert "  ULS snapshot 2026-11-22\n" in text and "downloaded unknown" not in text


def test_version_code_info_from_git(tmp_path):
    from fccasr.render import version
    repo = tmp_path / "repo"
    (repo / "exp").mkdir(parents=True)
    run = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)
    run("init", "-q", "-b", "main")
    (repo / "exp" / "a.py").write_text("x = 1\n")
    run("add", "-A")
    run("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "one")
    c = version.code_info(repo, repo / "exp")
    assert len(c["commit"]) == 40 and c["short"] == c["commit"][:7] and c["branch"] == "main"
    assert c["dirty"] is False and c["url"].endswith(c["commit"]) and c["commit_date"]
    (repo / "exp" / "a.py").write_text("x = 2\n")
    assert version.code_info(repo, repo / "exp")["dirty"] is True
    run("checkout", "-q", "--detach")
    assert version.code_info(repo, repo / "exp")["branch"] is None
    assert version.code_info(tmp_path / "not-a-repo") is None


def test_write_site_writes_version_json(tmp_path):
    """A demo render's version.json is marked synthetic and its counts match the beam index."""
    from fccasr.render import data as rdata
    from fccasr.render import demo, version
    towers = rdata.pack_towers(demo.towers(), demo.DEMO_SNAPSHOT, "synthetic sample", synthetic=True)
    beams = demo.beams(towers)
    written = site.write_site(tmp_path, towers, beams)
    assert tmp_path / "version.json" in written
    v = json.loads((tmp_path / "version.json").read_text())
    index = json.loads((tmp_path / "beams" / "index.json").read_text())
    assert v["synthetic"] is True and v["code"] is None and version.tag(v) == "synthetic sample"
    assert v["counts"] == {"structures": towers["meta"]["count"], "antennas": index["meta"]["antennas"],
                           "paths": index["meta"]["paths"], "sites": index["meta"]["sites"]}
    page = (tmp_path / "index.html").read_text()
    assert 'id="versions"' in page and 'id="fresh"' in page and "version.json" in page


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_about_panel_version_helpers():
    """#33: the page's own helpers give the freshness line, the tag and escaped rows."""
    check = Path(__file__).parent / "js" / "version_check.mjs"
    run = subprocess.run(["node", str(check), str(site.ASSETS / "index.html")], capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr
    out = json.loads(run.stdout)
    assert out["fresh"] == {"days": 6, "stale": False, "text": "FCC data from 2026-11-29, 6 days old."}
    assert out["stale"]["stale"] is True and out["stale"]["days"] == 21
    assert out["synthetic"]["text"].startswith("Synthetic") and out["none"] is None
    assert out["tag"] == "2026-11-29 · a1b2c3d+dirty" and out["synTag"] == "synthetic sample"
    labels = [r[0] for r in out["rows"]]
    assert labels == ["ASR towers", "ULS licences", "Check", "Density grid", "Counts", "Code", "Rendered"]
    rows = dict(out["rows"])
    assert "160,759 structures" in rows["Counts"]
    # #74: a missing download time is left out, a recorded one is shown
    assert rows["ULS licences"] == "<code>2026-11-22</code>"
    assert rows["ASR towers"] == "<code>2026-11-29</code>, downloaded 2026-11-30 03:00:00 UTC"
    assert "github.com/dhk/computational-experiments/commit/a1b2c3d4" in rows["Code"] and "uncommitted" in rows["Code"]
    hostile = dict(out["hostile"])
    assert "<img" not in hostile["ASR towers"] and "&lt;img" in hostile["ASR towers"]
    assert "Code" not in hostile  # a commit that is not a 40-hex SHA gets no link


def test_uls_snapshot_on_or_before_the_tower_week(built):
    from datetime import date
    uls_gold = built / "uls" / "gold"
    latest = data.uls_snapshot_from_parquet(uls_gold)
    if latest is None:
        pytest.skip("no ULS gold in this fixture")
    assert data.uls_snapshot_from_parquet(uls_gold, on_or_before=latest) == latest
    assert data.uls_snapshot_from_parquet(uls_gold, on_or_before=date(2000, 1, 1)) is None


def test_write_site_links_the_site_pages_only_when_asked(tmp_path, gold):
    towers = data.pack_towers(data.towers_from_parquet(gold), None, "test")
    site.write_site(tmp_path / "a", towers, data.empty_beams())
    plain = (tmp_path / "a" / "index.html").read_text()
    assert "<!--site-links-->" not in plain and 'href="/search/"' not in plain
    site.write_site(tmp_path / "b", towers, data.empty_beams(), canonical="https://fcc-wireless.dhk.io/",
                    site_links=site.SITE_LINKS)
    page = (tmp_path / "b" / "index.html").read_text()
    for label, href in site.SITE_LINKS:
        assert f'<a class="toplink" href="{href}">{label}</a>' in page
