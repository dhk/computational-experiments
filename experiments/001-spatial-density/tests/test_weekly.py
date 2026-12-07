import json
import os
import shutil
from datetime import UTC, date, datetime

import pytest

from fccasr import sample, weekly

VIAS = ["python", pytest.param("curl", marks=pytest.mark.skipif(not shutil.which("curl"),
                                                                 reason="curl not installed"))]


def _fcc(tmp_path, when=date(2026, 12, 6)):
    """A fake FCC folder (file:// URL) holding the reg and det zips, dated ``when``."""
    src = tmp_path / "fcc"
    src.mkdir()
    sample._zip(src / "r_tower.zip", sample.registrations(sample.SNAPSHOTS[0]))
    sample._zip(src / "d_tower.zip", sample.determinations())
    stamp = int(datetime(when.year, when.month, when.day, 12, tzinfo=UTC).timestamp())
    for p in src.iterdir():
        os.utime(p, (stamp, stamp))
    return src


def _run(tmp_path, src, **kw):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    return data, weekly.run(data, asr_families=("reg", "det"), uls_families=(),
                            asr_base_url=src.as_uri() + "/", **kw)


@pytest.mark.parametrize("via", VIAS)
def test_downloads_new_week_with_download_time(tmp_path, via):
    src = _fcc(tmp_path)
    data, [r] = _run(tmp_path, src, via=via)
    assert (r.source, r.status, r.snapshot_date) == ("asr", "downloaded", "2026-12-06")
    manifest = json.loads((data / "raw" / "2026-12-06" / "manifest.json").read_text())
    assert manifest["files"]["reg"]["retrieved_at"]  # issue #74: the download time is recorded
    assert set(manifest["files"]) == {"reg", "det"}


def test_skips_week_already_present(tmp_path):
    src = _fcc(tmp_path)
    data, _ = _run(tmp_path, src, via="python")
    before = (data / "raw" / "2026-12-06" / "manifest.json").read_text()
    _, [r] = _run(tmp_path, src, via="python")
    assert r.status == "present"
    assert (data / "raw" / "2026-12-06" / "manifest.json").read_text() == before


def test_leaves_folder_without_manifest_alone(tmp_path):
    src = _fcc(tmp_path)
    hand = tmp_path / "data" / "raw" / "2026-12-06"
    hand.mkdir(parents=True)
    (hand / "r_tower.zip").write_bytes(b"placed by hand")
    _, [r] = _run(tmp_path, src, via="python")
    assert r.status == "incomplete"
    assert (hand / "r_tower.zip").read_bytes() == b"placed by hand"
    assert not (hand / "manifest.json").exists()


def test_dry_run_downloads_nothing(tmp_path):
    src = _fcc(tmp_path)
    data, [r] = _run(tmp_path, src, via="python", dry_run=True)
    assert r.status == "would-download"
    assert not (data / "raw" / "2026-12-06").exists()


def test_flags_files_from_different_builds(tmp_path):
    src = _fcc(tmp_path)
    stamp = int(datetime(2026, 11, 29, 12, tzinfo=UTC).timestamp())
    os.utime(src / "d_tower.zip", (stamp, stamp))
    _, [r] = _run(tmp_path, src, via="python")
    assert r.status == "mixed-builds" and "d_tower.zip" in r.note


def test_no_date_downloads_nothing(tmp_path, monkeypatch):
    src = _fcc(tmp_path)
    monkeypatch.setattr(weekly, "last_modified", lambda url, via="auto": None)
    data, [r] = _run(tmp_path, src)
    assert r.status == "no-date"
    assert not (data / "raw").exists() or not any((data / "raw").iterdir())


def test_main_exit_codes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(weekly, "last_modified", lambda url, via="auto": None)
    (tmp_path / "data").mkdir()
    assert weekly.main(["--data", str(tmp_path / "data"), "--dry-run"]) == 2
    out = json.loads(capsys.readouterr().out)
    assert {r["source"] for r in out["results"]} == {"asr", "uls"}
