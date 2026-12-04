import hashlib
import json
from datetime import date

from fccasr import sample
from fccasr.acquire import acquire


def test_acquire_records_provenance(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    for fam, members in (("r_tower.zip", sample.registrations(sample.SNAPSHOTS[0])),
                         ("d_tower.zip", sample.determinations())):
        sample._zip(src / fam, members)
    snap_dir = acquire(tmp_path / "raw", base_url=src.as_uri() + "/", families=("reg", "det"),
                       snapshot_date=date(2026, 11, 22))
    manifest = json.loads((snap_dir / "manifest.json").read_text())
    assert manifest["snapshot_date"] == "2026-11-22"
    reg = manifest["files"]["reg"]
    assert reg["sha256"] == hashlib.sha256((src / "r_tower.zip").read_bytes()).hexdigest()
    assert reg["bytes"] == (src / "r_tower.zip").stat().st_size
    assert reg["last_modified"]  # set by the server (here, the file handler)
    assert (snap_dir / "r_tower.zip").exists() and not (tmp_path / "raw" / "_incoming" / "r_tower.zip").exists()
