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


def parse_downloaded_at(value: str) -> str:
    """A download time given by hand (issue #74): a date (``2026-12-04``) is kept as the date; a time
    must carry its offset (``2026-12-04T15:00-08:00`` or ``...Z``) and is stored in UTC. A time with
    no offset is refused, because lobster runs on UTC and DHK's dates are Pacific."""
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        pass
    try:
        t = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(f"--downloaded-at {value!r}: give a date (2026-12-04) or an ISO time with "
                         "an offset (2026-12-04T15:00-08:00)") from None
    if t.tzinfo is None:
        raise ValueError(f"--downloaded-at {value!r} has no offset; add one, e.g. -08:00 or Z")
    return t.astimezone(timezone.utc).isoformat(timespec="seconds")


def register_files(snap_dir: Path, snapshot_date: date, names: dict, downloaded_at: str | None = None) -> Path:
    """Write a manifest for the zips in ``snap_dir`` named in ``names`` (family -> file name).

    A file already in the manifest with the same SHA-256 keeps its ``url``, ``last_modified`` and
    ``retrieved_at``, so registering again never loses what ``acquire`` recorded. ``downloaded_at``
    (see ``parse_downloaded_at``) sets ``retrieved_at`` for every file, marked
    ``retrieved_at_source: "given to register"``."""
    snap_dir = Path(snap_dir)
    when = parse_downloaded_at(downloaded_at) if downloaded_at else None
    try:
        old = read_manifest(snap_dir).get("files", {})
    except (OSError, ValueError):
        old = {}
    files = {}
    for fam, name in names.items():
        p = snap_dir / name
        if not p.exists():
            continue
        entry = {"url": None, "retrieved_at": None, "last_modified": None,
                 "bytes": p.stat().st_size, "sha256": sha256_file(p), "file": p.name}
        prev = old.get(fam)
        if isinstance(prev, dict) and prev.get("sha256") == entry["sha256"]:
            for k in ("url", "retrieved_at", "last_modified", "retrieved_at_source"):
                if prev.get(k) is not None:
                    entry[k] = prev[k]
        if when:
            entry["retrieved_at"] = when
            entry["retrieved_at_source"] = "given to register"
        files[fam] = entry
    write_manifest(snap_dir, snapshot_date, files)
    return snap_dir


def register_local(snap_dir: Path, snapshot_date: date, downloaded_at: str | None = None) -> Path:
    """Write a manifest for zips placed in ``snap_dir`` by hand (no download)."""
    return register_files(snap_dir, snapshot_date, {fam: spec["zip"] for fam, spec in FAMILIES.items()},
                          downloaded_at)


def write_manifest(snap_dir: Path, snapshot_date: date, files: dict) -> None:
    manifest = {
        "snapshot_date": snapshot_date.isoformat(),
        "pipeline_version": __version__,
        "files": files,
    }
    (snap_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


def read_manifest(snap_dir: Path) -> dict:
    return json.loads((Path(snap_dir) / "manifest.json").read_text())
