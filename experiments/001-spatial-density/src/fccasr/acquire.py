"""Download the FCC complete ASR files and record their provenance.

Writes ``<raw_root>/<snapshot_date>/<zip>`` plus ``manifest.json``. The
snapshot date defaults to the UTC date of the registrations file's HTTP
``Last-Modified`` header, which the FCC sets when it builds the Sunday files.
"""

from __future__ import annotations

import email.utils
import hashlib
import json
import shutil
import subprocess
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

from . import __version__
from .schema import COMPLETE_FILE_BASE_URL, FAMILIES

CHUNK = 1 << 20


def _fetch(url: str, dest: Path, via: str = "auto") -> dict:
    """Download ``url`` to ``dest`` with curl (when available) or Python's urllib.

    data.fcc.gov has answered urllib with HTTP 403 while serving curl, so
    ``auto`` prefers curl when it is on the PATH.
    """
    if via == "auto":
        via = "curl" if shutil.which("curl") else "python"
    print(f"downloading {url} with {via}", flush=True)
    if via == "curl":
        return _fetch_curl(url, dest)
    if via != "python":
        raise ValueError(f"unknown downloader {via!r}; use auto, curl or python")
    return _fetch_python(url, dest)


def _fetch_curl(url: str, dest: Path) -> dict:
    tmp = dest.with_suffix(dest.suffix + ".part")
    # -f fails on HTTP errors, -L follows redirects, -R keeps the server's
    # Last-Modified time on the file, which sets the snapshot date.
    subprocess.run(["curl", "-fLR", "--retry", "3", "-o", str(tmp), url], check=True)
    last_modified = email.utils.formatdate(tmp.stat().st_mtime, usegmt=True)
    tmp.replace(dest)
    return {
        "url": url,
        "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "last_modified": last_modified,
        "bytes": dest.stat().st_size,
        "sha256": sha256_file(dest),
    }


def _fetch_python(url: str, dest: Path) -> dict:
    tmp = dest.with_suffix(dest.suffix + ".part")
    sha = hashlib.sha256()
    size = 0
    req = urllib.request.Request(url, headers={"User-Agent": f"fccasr/{__version__}"})
    with urllib.request.urlopen(req, timeout=300) as resp, open(tmp, "wb") as out:
        last_modified = resp.headers.get("Last-Modified")
        while chunk := resp.read(CHUNK):
            sha.update(chunk)
            size += len(chunk)
            out.write(chunk)
    tmp.replace(dest)
    return {
        "url": url,
        "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "last_modified": last_modified,
        "bytes": size,
        "sha256": sha.hexdigest(),
    }


def _last_modified_date(header: str | None) -> date | None:
    if not header:
        return None
    return email.utils.parsedate_to_datetime(header).astimezone(timezone.utc).date()


def sha256_file(path: Path) -> str:
    sha = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(CHUNK):
            sha.update(chunk)
    return sha.hexdigest()


def acquire(raw_root: Path, base_url: str = COMPLETE_FILE_BASE_URL,
            snapshot_date: date | None = None, families=("reg", "app", "det"),
            via: str = "auto") -> Path:
    """Download each family's complete zip. Returns the snapshot directory."""
    raw_root = Path(raw_root)
    staging = raw_root / "_incoming"
    staging.mkdir(parents=True, exist_ok=True)
    files = {}
    for fam in families:
        name = FAMILIES[fam]["zip"]
        files[fam] = _fetch(base_url + name, staging / name, via=via)
        files[fam]["file"] = name

    snap = snapshot_date or _last_modified_date(files.get("reg", {}).get("last_modified")) \
        or datetime.now(timezone.utc).date()
    snap_dir = raw_root / snap.isoformat()
    snap_dir.mkdir(parents=True, exist_ok=True)
    for info in files.values():
        shutil.move(str(staging / info["file"]), snap_dir / info["file"])
    write_manifest(snap_dir, snap, files)
    return snap_dir


def register_local(snap_dir: Path, snapshot_date: date) -> Path:
    """Write a manifest for zips placed in ``snap_dir`` by hand (no download)."""
    snap_dir = Path(snap_dir)
    files = {}
    for fam, spec in FAMILIES.items():
        p = snap_dir / spec["zip"]
        if p.exists():
            files[fam] = {"url": None, "retrieved_at": None, "last_modified": None,
                          "bytes": p.stat().st_size, "sha256": sha256_file(p), "file": p.name}
    write_manifest(snap_dir, snapshot_date, files)
    return snap_dir


def write_manifest(snap_dir: Path, snapshot_date: date, files: dict) -> None:
    manifest = {
        "snapshot_date": snapshot_date.isoformat(),
        "pipeline_version": __version__,
        "files": files,
    }
    (snap_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


def read_manifest(snap_dir: Path) -> dict:
    return json.loads((Path(snap_dir) / "manifest.json").read_text())
