"""Download the FCC complete ULS licence files and record their provenance.

Writes ``<data>/uls/raw/<snapshot_date>/<zip>`` plus ``manifest.json``, the same
shape as the ASR raw snapshots. The snapshot date defaults to the UTC date of
the first family's HTTP ``Last-Modified`` header. Downloads use curl when it is
installed, because data.fcc.gov has answered Python's urllib with HTTP 403.
"""

from __future__ import annotations

import shutil
from datetime import UTC, date, datetime
from pathlib import Path

from ..acquire import (
    _fetch,
    _last_modified_date,
    read_manifest,
    sha256_file,
    write_manifest,
)
from .layouts import COMPLETE_FILE_BASE_URL, FAMILIES

DEFAULT_FAMILIES = tuple(FAMILIES)

__all__ = ["DEFAULT_FAMILIES", "acquire", "read_manifest", "register_local", "uls_raw_root"]


def uls_raw_root(data_root: Path) -> Path:
    return Path(data_root) / "uls" / "raw"


def acquire(raw_root: Path, base_url: str = COMPLETE_FILE_BASE_URL, snapshot_date: date | None = None,
            families=DEFAULT_FAMILIES, via: str = "auto") -> Path:
    """Download each family's complete licence zip. Returns the snapshot directory."""
    raw_root = Path(raw_root)
    unknown = set(families) - set(FAMILIES)
    if unknown:
        raise ValueError(f"unknown ULS families {sorted(unknown)}; use some of {list(FAMILIES)}")
    staging = raw_root / "_incoming"
    staging.mkdir(parents=True, exist_ok=True)
    files = {}
    for fam in families:
        name = FAMILIES[fam]
        files[fam] = _fetch(base_url + name, staging / name, via=via)
        files[fam]["file"] = name
    first = files[families[0]] if families else {}
    snap = snapshot_date or _last_modified_date(first.get("last_modified")) or datetime.now(UTC).date()
    snap_dir = raw_root / snap.isoformat()
    snap_dir.mkdir(parents=True, exist_ok=True)
    for info in files.values():
        shutil.move(str(staging / info["file"]), snap_dir / info["file"])
    write_manifest(snap_dir, snap, files)
    return snap_dir


def register_local(snap_dir: Path, snapshot_date: date) -> Path:
    """Write a manifest for licence zips placed in ``snap_dir`` by hand (no download)."""
    snap_dir = Path(snap_dir)
    files = {}
    for fam, name in FAMILIES.items():
        p = snap_dir / name
        if p.exists():
            files[fam] = {"url": None, "retrieved_at": None, "last_modified": None,
                          "bytes": p.stat().st_size, "sha256": sha256_file(p), "file": p.name}
    write_manifest(snap_dir, snapshot_date, files)
    return snap_dir
