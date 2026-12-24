"""Register NIC bulk files saved by hand into ``raw/<snapshot_date>/``.

FFIEC publishes the files at https://www.ffiec.gov/npw/FinancialReport/DataDownload
without stable per-file links, and an independent project reports that it blocks
automated downloads (https://github.com/mplosser/data_nic). So this module does
not download: save the five CSV zips by hand, then run ``bankdata register``.
Use the date the download page shows for the files as the snapshot date, not
the day you downloaded them.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path

from .schema import FAMILIES, Family

SOURCE_PAGE = "https://www.ffiec.gov/npw/FinancialReport/DataDownload"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_file(snap_dir: Path, family: Family) -> Path | None:
    for p in sorted(snap_dir.iterdir()):
        if p.is_file() and p.suffix.lower() in (".zip", ".csv") and p.stem.upper() == family.stem:
            return p
    return None


def register(snap_dir: Path, snapshot_date: date) -> Path:
    """Write ``manifest.json`` for the five files in ``snap_dir``; returns its path."""
    snap_dir = Path(snap_dir)
    if not snap_dir.is_dir():
        raise FileNotFoundError(f"{snap_dir} does not exist; save the NIC zips there first")
    files, missing = {}, []
    for fam in FAMILIES:
        p = find_file(snap_dir, fam)
        if p is None:
            missing.append(f"{fam.stem}.zip")
            continue
        files[fam.key] = {
            "file": p.name,
            "bytes": p.stat().st_size,
            "sha256": sha256(p),
            "mtime": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat(),
        }
    if missing:
        raise FileNotFoundError(f"{snap_dir} is missing {', '.join(missing)} (download from {SOURCE_PAGE})")
    manifest = {
        "snapshot_date": snapshot_date.isoformat(),
        "source_page": SOURCE_PAGE,
        "registered_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": files,
    }
    out = snap_dir / "manifest.json"
    out.write_text(json.dumps(manifest, indent=2) + "\n")
    return out


def read_manifest(snap_dir: Path) -> dict:
    p = Path(snap_dir) / "manifest.json"
    if not p.exists():
        raise FileNotFoundError(f"{p} not found; run `bankdata register <date>` first")
    manifest = json.loads(p.read_text())
    for key, meta in manifest["files"].items():
        actual = sha256(Path(snap_dir) / meta["file"])
        if actual != meta["sha256"]:
            raise ValueError(f"{meta['file']} changed since it was registered ({actual} != {meta['sha256']})")
    return manifest
