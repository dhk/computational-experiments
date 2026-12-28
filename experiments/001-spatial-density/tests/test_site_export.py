"""The static export for the tower site (site/): gold only, gated pages, no contact details."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from fccasr import pipeline as asr_pipeline
from fccasr import sample as asr_sample
from fccasr import site_export
from fccasr.uls import pipeline, sample

EXP = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def root(tmp_path_factory) -> Path:
    r = tmp_path_factory.mktemp("site") / "data"
    asr_sample.write_sample(r / "raw")
    asr_pipeline.rebuild(r)
    sample.write_sample(pipeline.paths(r)["raw"])
    pipeline.rebuild(r)
    return r


def _export(root: Path, out: Path, **kw) -> dict:
    return site_export.export(root / "gold", out, uls_gold=root / "uls" / "gold", **kw)


def _keys(v) -> list[str]:
    if isinstance(v, dict):
        return [k.lower() for k in v] + [k for x in v.values() for k in _keys(x)]
    if isinstance(v, list):
        return [k for x in v for k in _keys(x)]
    return []


def _read(p: Path):
    return json.loads(p.read_text())


def test_linked_gate_pages_only_structures_with_licences(root, tmp_path):
    meta = _export(root, tmp_path, gate="linked")
    pages = sorted(p.stem for p in (tmp_path / "structures").glob("*.json"))
    assert meta["counts"]["structure_pages"] == len(pages) > 0
    assert meta["counts"]["linked_structures"] == len(pages)
    for reg in pages:
        doc = _read(tmp_path / "structures" / f"{reg}.json")
        assert doc["antennas"] or doc["paths"], reg
        assert doc["status"] in site_export.CURRENT_STATUSES
    # Every structure with coordinates is searchable, with or without a page.
    rows = [r for f in (tmp_path / "search" / "reg").glob("*.json") for r in _read(f)]
    assert len(rows) == meta["counts"]["structures"]
    assert {r[0] for r in rows if r[5]} == set(pages)
    assert any(not r[5] for r in rows), "the sample has a structure without a page"


def test_current_gate_pages_every_built_or_granted_structure(root, tmp_path):
    meta = _export(root, tmp_path)
    assert meta["gate"] == "current" == site_export.DEFAULT_GATE
    assert meta["counts"]["structure_pages"] == meta["counts"]["current_structures"]
    assert meta["counts"]["current_structures"] >= meta["counts"]["linked_structures"]
    with pytest.raises(site_export.SiteExportError):
        _export(root, tmp_path, gate="everything")


def test_structure_files_carry_no_snapshot_date_or_contact_details(root, tmp_path):
    _export(root, tmp_path)
    for f in (tmp_path / "structures").glob("*.json"):
        doc = json.loads(f.read_text())
        assert "snapshot_date" not in doc, "a page changes only when its own data does"
        # Field names, not values: a business may be named "1200 SIXTH STREET LLC".
        keys = _keys(doc)
        for banned in ("street", "address", "contact", "email", "phone", "attention", "licensee", "frn"):
            assert not any(banned in k for k in keys), (f.name, banned)
        assert doc["owner"]["status"] in ("named", "withheld", "not_given")
        if doc["owner"]["status"] != "named":
            assert doc["owner"]["name"] is None
        assert doc["map_url"].startswith("/#map=12/") and doc["map_url"].endswith(f"&s={doc['registration_number']}")


def test_withheld_owner_names_stay_withheld(root, tmp_path):
    _export(root, tmp_path, gate="current")
    import duckdb
    withheld = {r[0] for r in duckdb.sql(
        f"select registration_number from read_parquet('{root / 'gold' / 'dim_owner.parquet'}') "
        "where entity_name is null").fetchall()}
    for f in (tmp_path / "structures").glob("*.json"):
        doc = _read(f)
        if doc["registration_number"] in withheld:
            assert doc["owner"]["name"] is None


def test_paths_link_both_ends_and_hubs_list_every_page(root, tmp_path):
    meta = _export(root, tmp_path)
    pages = {p.stem for p in (tmp_path / "structures").glob("*.json")}
    for reg in pages:
        for p in _read(tmp_path / "structures" / f"{reg}.json")["paths"]:
            other = p["other_end"]["registration_number"]
            assert p["other_end"]["has_page"] == (other in pages)
    listed = set()
    for st in meta["states"]:
        place = _read(tmp_path / "places" / f"{st['state_code']}.json")
        assert place["structure_pages"] == st["structure_pages"]
        for c in place["cities"]:
            listed |= {s["registration_number"] for s in c["structures"]}
    assert listed == pages


def test_reexport_removes_pages_that_no_longer_pass(root, tmp_path):
    _export(root, tmp_path, gate="current")
    many = len(list((tmp_path / "structures").glob("*.json")))
    _export(root, tmp_path, gate="linked")
    assert len(list((tmp_path / "structures").glob("*.json"))) <= many
    assert _read(tmp_path / "meta.json")["gate"] == "linked"


def test_helpers():
    assert site_export.place_name("SAINT LOUIS") == "Saint Louis"
    assert site_export.place_name("  ") is None
    assert site_export.slugify("Winston-Salem, NC") == "winston-salem-nc"
    assert site_export.slugify(None) == "unknown"
    assert site_export.title_for("Monopole", "Exampleville", "KS", "1000001") == "Monopole in Exampleville, KS (ASR 1000001)"
    assert site_export.title_for("Monopole", None, None, "1") == "Monopole (ASR 1)"


def test_cli_needs_an_absolute_out(root):
    r = subprocess.run([sys.executable, "-m", "fccasr", "--data", str(root), "site-export", "--out", "relative"],
                       capture_output=True, text=True, cwd=EXP)
    assert r.returncode != 0 and "absolute" in r.stderr


def test_an_export_with_no_pages_still_has_its_folders(root, tmp_path):
    meta = site_export.export(root / "gold", tmp_path, gate="linked")  # no ULS gold: linked pages nothing
    assert meta["counts"]["structure_pages"] == 0
    for sub in ("structures", "places", "search/reg"):
        assert (tmp_path / sub).is_dir(), sub
    assert meta["states"] == []



def test_an_older_snapshot_shows_only_the_history_known_then(root, tmp_path):
    from datetime import date
    first = date(2026, 11, 22)
    _export(root, tmp_path, snapshot_date=first, gate="current")
    for f in (tmp_path / "structures").glob("*.json"):
        hist = _read(f)["status_history"]
        assert all(v["valid_from"] is None or v["valid_from"] <= first.isoformat() for v in hist), f.name
        assert sum(v["valid_to"] is None for v in hist) <= 1, f.name


def _altered_gold(root: Path, tmp_path: Path, owner_sql: str, structure_sql: str) -> Path:
    """A copy of the sample gold with dim_owner and dim_structure rewritten by the given selects."""
    import shutil

    import duckdb

    gold = tmp_path / "gold"
    shutil.copytree(root / "gold", gold)
    con = duckdb.connect()
    for t, sql in (("dim_owner", owner_sql), ("dim_structure", structure_sql)):
        src = root / "gold" / f"{t}.parquet"
        con.sql(f"copy ({sql.format(src=src)}) to '{gold / f'{t}.parquet'}' (format parquet)")
    return gold


def test_runs_of_spaces_collapse_and_structures_with_no_state_get_a_hub(root, tmp_path):
    first = _export(root, tmp_path / "before")
    reg = sorted(p.stem for p in (tmp_path / "before" / "structures").glob("*.json"))[0]
    gold = _altered_gold(
        root, tmp_path,
        "select * replace (case when entity_name is not null then '  ACME   TOWERS  LLC ' end as entity_name) from '{src}'",
        "select * replace (null as structure_state_code) from '{src}'")
    out = tmp_path / "after"
    meta = site_export.export(gold, out, uls_gold=root / "uls" / "gold")
    assert meta["counts"]["structure_pages"] == first["counts"]["structure_pages"]
    doc = _read(out / "structures" / f"{reg}.json")
    names = {_read(f)["owner"]["name"] for f in (out / "structures").glob("*.json")} - {None}
    assert names == {"ACME TOWERS LLC"}, "the sample has a named owner on a page"
    assert doc["location"]["state_code"] is None
    # Every page sits under the "State not given" hub, so a crawler following hubs still reaches it.
    assert [s["state_code"] for s in meta["states"]] == [site_export.NO_STATE]
    assert meta["states"][0]["state"] == site_export.NO_STATE_NAME
    hub = _read(out / "places" / f"{site_export.NO_STATE}.json")
    linked = {s["registration_number"] for c in hub["cities"] for s in c["structures"]}
    assert linked == {p.stem for p in (out / "structures").glob("*.json")}


def test_clean_text():
    assert site_export.clean_text("  A\t B  ") == "A B"
    assert site_export.clean_text("   ") is None
    assert site_export.clean_text(None) is None


def test_licences_come_from_the_same_week_as_the_towers(root, tmp_path):
    """Gold can hold later ULS weeks than the ASR week exported (2026-12-27 ULS beside a 12-06 site):
    the export takes the latest ULS week on or before the ASR week, or the one it is given."""
    from datetime import date

    import duckdb

    ant = root / "uls" / "gold" / "uls_fact_antenna_snapshot.parquet"
    weeks = sorted(r[0] for r in duckdb.connect().sql(f"select distinct snapshot_date from read_parquet('{ant}')").fetchall())
    first = date(2026, 11, 22)
    meta = _export(root, tmp_path / "a", snapshot_date=first)
    assert meta["uls_snapshot_date"] == max(w for w in weeks if w <= first)
    assert _export(root, tmp_path / "b")["uls_snapshot_date"] == max(weeks)
    pinned = _export(root, tmp_path / "c", uls_snapshot_date=weeks[0])
    assert pinned["uls_snapshot_date"] == weeks[0]
