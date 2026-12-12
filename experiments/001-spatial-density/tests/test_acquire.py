import hashlib
import json
import shutil
from datetime import date

import pytest

from fccasr import sample
from fccasr.acquire import acquire


@pytest.mark.parametrize("via", [
    "python",
    pytest.param("curl", marks=pytest.mark.skipif(not shutil.which("curl"), reason="curl not installed")),
])
def test_acquire_records_provenance(tmp_path, via):
    src = tmp_path / "src"
    src.mkdir()
    for fam, members in (("r_tower.zip", sample.registrations(sample.SNAPSHOTS[0])),
                         ("d_tower.zip", sample.determinations())):
        sample._zip(src / fam, members)
    snap_dir = acquire(tmp_path / "raw", base_url=src.as_uri() + "/", families=("reg", "det"),
                       snapshot_date=date(2026, 11, 22), via=via)
    manifest = json.loads((snap_dir / "manifest.json").read_text())
    assert manifest["snapshot_date"] == "2026-11-22"
    reg = manifest["files"]["reg"]
    assert reg["sha256"] == hashlib.sha256((src / "r_tower.zip").read_bytes()).hexdigest()
    assert reg["bytes"] == (src / "r_tower.zip").stat().st_size
    assert reg["last_modified"]  # set by the server (here, the file handler)
    assert (snap_dir / "r_tower.zip").exists() and not (tmp_path / "raw" / "_incoming" / "r_tower.zip").exists()


def _zips(snap, names):
    snap.mkdir(parents=True)
    for n in names:
        (snap / n).write_bytes(n.encode())


def test_register_records_given_download_date(tmp_path):
    """#74: register --downloaded-at writes retrieved_at for every file, marked as given by hand."""
    from fccasr.acquire import register_local
    from fccasr.render.version import downloaded_at
    from fccasr.schema import FAMILIES
    snap = tmp_path / "raw" / "2026-11-29"
    _zips(snap, [FAMILIES[f]["zip"] for f in ("reg", "app", "det")])
    register_local(snap, date(2026, 11, 29))
    files = json.loads((snap / "manifest.json").read_text())["files"]
    assert {f["retrieved_at"] for f in files.values()} == {None} and downloaded_at(snap) is None
    register_local(snap, date(2026, 11, 29), downloaded_at="2026-12-04")
    files = json.loads((snap / "manifest.json").read_text())["files"]
    assert set(files) == {"reg", "app", "det"}
    assert all(f["retrieved_at"] == "2026-12-04" and f["retrieved_at_source"] == "given to register"
               for f in files.values())
    assert downloaded_at(snap) == "2026-12-04"
    # registering again without the option keeps the date for unchanged files
    register_local(snap, date(2026, 11, 29))
    assert downloaded_at(snap) == "2026-12-04"
    # a file whose bytes changed loses what was recorded for the old bytes
    (snap / FAMILIES["reg"]["zip"]).write_bytes(b"new bytes")
    register_local(snap, date(2026, 11, 29))
    files = json.loads((snap / "manifest.json").read_text())["files"]
    assert files["reg"]["retrieved_at"] is None and files["app"]["retrieved_at"] == "2026-12-04"


def test_register_keeps_what_acquire_recorded(tmp_path):
    """#74: registering an acquired snapshot again keeps its url, Last-Modified and retrieved_at."""
    from fccasr.acquire import read_manifest, register_local
    src = tmp_path / "src"
    src.mkdir()
    sample._zip(src / "r_tower.zip", sample.registrations(sample.SNAPSHOTS[0]))
    snap_dir = acquire(tmp_path / "raw", base_url=src.as_uri() + "/", families=("reg",),
                       snapshot_date=date(2026, 11, 22), via="python")
    before = read_manifest(snap_dir)["files"]
    assert before["reg"]["retrieved_at"] and before["reg"]["url"]
    register_local(snap_dir, date(2026, 11, 22))
    assert read_manifest(snap_dir)["files"] == before


@pytest.mark.parametrize("given, stored", [
    ("2026-12-04", "2026-12-04"),
    ("2026-12-04T15:30:00-08:00", "2026-12-04T23:30:00+00:00"),
    ("2026-12-04T23:30:00Z", "2026-12-04T23:30:00+00:00"),
])
def test_parse_downloaded_at(given, stored):
    from fccasr.acquire import parse_downloaded_at
    assert parse_downloaded_at(given) == stored


@pytest.mark.parametrize("bad", ["2026-12-04T15:30:00", "last friday", "2026-13-01"])
def test_parse_downloaded_at_refuses_ambiguous_or_bad(bad):
    from fccasr.acquire import parse_downloaded_at
    with pytest.raises(ValueError):
        parse_downloaded_at(bad)


def test_cli_register_downloaded_at(tmp_path, capsys):
    from fccasr import cli
    from fccasr.render.version import downloaded_at
    from fccasr.schema import FAMILIES
    from fccasr.uls.acquire import uls_raw_root
    from fccasr.uls.layouts import FAMILIES as ULS_FAMILIES
    asr = tmp_path / "raw" / "2026-11-29"
    _zips(asr, [FAMILIES["reg"]["zip"]])
    uls = uls_raw_root(tmp_path) / "2026-11-29"
    _zips(uls, list(ULS_FAMILIES.values())[:2])
    cli.main(["--data", str(tmp_path), "register", "2026-11-29", "--downloaded-at", "2026-12-04"])
    cli.main(["--data", str(tmp_path), "uls-register", "2026-11-29", "--downloaded-at", "2026-12-04T09:00Z"])
    assert downloaded_at(asr) == "2026-12-04" and downloaded_at(uls) == "2026-12-04T09:00:00+00:00"
    with pytest.raises(SystemExit):
        cli.main(["--data", str(tmp_path), "register", "2026-11-29", "--downloaded-at", "2026-12-04T09:00"])
    assert "no offset" in capsys.readouterr().err
