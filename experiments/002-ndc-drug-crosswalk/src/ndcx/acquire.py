"""Download the sources that have stable URLs, register files placed by hand, and record provenance.

Three sources have a stable download address: FDA's ``ndctext.zip`` and
``ndc_excluded.zip``, and NLM's current RxNorm prescribable release. NADAC,
SDUD and the MDRP product file are found through data.medicaid.gov's
catalogue (``--medicaid``). The ASP files and NSDE change address with each
release, so they are downloaded by hand into ``raw/<snapshot_date>/`` under
the names in ``data/README.md`` and then registered (the side-load path). None of these URLs could be fetched
from the environment this was written in; the first ``acquire`` run checks them.

``manifest.json`` records, per file: URL (or null when placed by hand),
retrieval time, HTTP Last-Modified, size and SHA-256.
"""

from __future__ import annotations

import email.utils
import hashlib
import json
import re
import shutil
import subprocess
import urllib.request
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

from . import __version__
from .sources import SOURCES, check_licence_free, family_of, find_files

CHUNK = 1 << 20
MANIFEST = "manifest.json"


def acquire_targets(families=None) -> dict[str, str]:
    """File name -> URL for every source with a stable download address (only ``families``, if given)."""
    out = {}
    for s in SOURCES:
        if s.acquire_url and (families is None or s.family in families):
            out[s.acquire_url.rsplit("/", 1)[1]] = s.acquire_url
    if families is not None:
        unknown = sorted(set(families) - {s.family for s in SOURCES if s.acquire_url})
        if unknown:
            known = sorted({s.family for s in SOURCES if s.acquire_url})
            raise ValueError(f"no download address for {unknown}; families with one: {known}")
    return out


def sha256_file(path: Path) -> str:
    sha = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(CHUNK):
            sha.update(chunk)
    return sha.hexdigest()


def _fetch(url: str, dest: Path, via: str = "auto", finish: bool = True) -> dict:
    """Download ``url`` to ``dest.part`` and check it; with ``finish`` (default) move it to ``dest``.
    The manifest entry's size and checksum are the part file's, so a caller can record them first."""
    if via == "auto":
        via = "curl" if shutil.which("curl") else "python"
    print(f"downloading {url} with {via}", flush=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    if via == "curl":
        # -f fails on HTTP errors, -L follows redirects, -R keeps Last-Modified on the file.
        subprocess.run(["curl", "-fLR", "--retry", "3", "-o", str(tmp), url], check=True)
        last_modified = email.utils.formatdate(tmp.stat().st_mtime, usegmt=True)
    elif via == "python":
        req = urllib.request.Request(url, headers={"User-Agent": f"ndcx/{__version__}"})
        with urllib.request.urlopen(req, timeout=600) as resp, open(tmp, "wb") as out:
            last_modified = resp.headers.get("Last-Modified")
            while chunk := resp.read(CHUNK):
                out.write(chunk)
    else:
        raise ValueError(f"unknown downloader {via!r}; use auto, curl or python")
    if dest.suffix.lower() == ".zip" and not zipfile.is_zipfile(tmp):
        # Some servers answer a missing file with a redirect to an HTML error page,
        # which curl -fL saves without complaint (NLM did this for MeSH).
        size = tmp.stat().st_size
        tmp.unlink()
        raise ValueError(f"{url} did not return a zip file ({size:,} bytes); nothing saved")
    info = {"url": url, "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "last_modified": last_modified, "bytes": tmp.stat().st_size, "sha256": sha256_file(tmp)}
    if finish:
        tmp.replace(dest)
    return info


def _done(snap_dir: Path, name: str, entry: dict) -> bool:
    """Whether a file the manifest lists is in place with its recorded checksum, finishing a move
    that a crash interrupted (manifest written, ``.part`` not yet renamed). Raises when neither."""
    dest, part = snap_dir / name, snap_dir / f"{name}.part"
    if not dest.exists() and part.exists() and sha256_file(part) == entry.get("sha256"):
        part.replace(dest)
    if not dest.exists():
        raise FileExistsError(f"{snap_dir}/{MANIFEST} lists {name} but the file is gone; nothing downloaded. "
                              "Check the folder by hand")
    if sha256_file(dest) != entry.get("sha256"):
        raise FileExistsError(f"{dest} no longer matches the checksum in {MANIFEST}; nothing downloaded. "
                              "Raw files are never replaced: check it by hand")
    return True


def acquire(raw_root: Path, snapshot_date: date | None = None, targets: dict[str, str] | None = None,
            via: str = "auto", out=print) -> Path:
    """Download each stable-URL source into ``raw/<snapshot_date>/`` (default: today, UTC).

    Files already registered in that snapshot are kept, so hand-placed CMS files and downloads can
    share one snapshot. Each download is recorded as it finishes: its manifest entry is written, then
    the checked ``.part`` file takes its name. So when a later download fails, a retry with the same
    sources skips the ones already recorded (after checking their checksum) and fetches the rest.

    A file is never replaced. The call refuses before downloading anything when a target's name, or
    another file of the same family (except families that append several files), is in the snapshot
    without being a recorded download of that same target, or when a recorded file has changed.
    """
    snap = snapshot_date or datetime.now(timezone.utc).date()
    snap_dir = Path(raw_root) / snap.isoformat()
    targets = targets or acquire_targets()
    files = read_manifest(snap_dir)["files"] if (snap_dir / MANIFEST).exists() else {}
    present = [p.name for p in snap_dir.iterdir() if p.is_file() and not p.name.endswith(".part")] \
        if snap_dir.exists() else []
    resumed = {n for n, url in targets.items() if n in files and files[n].get("url") == url}
    for n in sorted(resumed):
        _done(snap_dir, n, files[n])
    fetch = {n: url for n, url in targets.items() if n not in resumed}
    multi = {s.family for s in SOURCES if s.multi}  # these append several files to one partition
    clash = sorted({n for n in fetch if n in files or n in present}
                   | {p for p in present for n in fetch if p not in resumed
                      and family_of(p) and family_of(p) == family_of(n) and family_of(p) not in multi})
    if clash:
        raise FileExistsError(f"{snap_dir} already has {clash}; raw files are never replaced. "
                              "Pick the sources still missing with --source, or a new --snapshot-date")
    if resumed:
        out(f"already downloaded into {snap_dir}, checksum checked: {', '.join(sorted(resumed))}")
    snap_dir.mkdir(parents=True, exist_ok=True)
    for name, url in fetch.items():
        try:
            files[name] = _fetch(url, snap_dir / name, via=via, finish=False)
        except BaseException:
            (snap_dir / f"{name}.part").unlink(missing_ok=True)  # the ones recorded so far stay
            raise
        write_manifest(snap_dir, snap, files)  # recorded before the name exists: a crash leaves a .part to finish
        (snap_dir / f"{name}.part").replace(snap_dir / name)
    if not files:
        write_manifest(snap_dir, snap, files)
    return snap_dir


MEDICAID_CATALOGUE = "https://data.medicaid.gov/api/1/metastore/schemas/dataset/items"
# Canonical name prefix -> regex on the dataset title in data.medicaid.gov's catalogue.
# The titles follow the pattern CMS used on data.medicaid.gov when this was written
# and are matched loosely; unverified from here (the proxy refused the host).
MEDICAID_DATASETS = {
    "nadac": r"(?i)^nadac\s*\(national average drug acquisition cost\)\s*(?P<year>20\d\d)\b",
    "sdud": r"(?i)^state drug utilization data\b.*\b(?P<year>20\d\d)\b",
    "mdrp_product": r"(?i)drug products in the medicaid drug rebate program",
}


def medicaid_targets(catalogue: list[dict], years: dict[str, int | None] | None = None) -> dict[str, str]:
    """File name -> CSV URL for NADAC, SDUD and the MDRP product file, from the catalogue.

    ``catalogue`` is the JSON list that ``MEDICAID_CATALOGUE`` returns (DKAN
    metastore items, each with ``title`` and ``distribution[].downloadURL``).
    NADAC and SDUD are published one dataset per year: ``years`` picks one
    (default: the latest year in the catalogue). SDUD is large, so load one
    year and size it before fetching the rest.
    """
    years = years or {}
    out: dict[str, str] = {}
    best: dict[str, tuple[int, str]] = {}
    for item in catalogue:
        title = (item.get("title") or "").strip()
        csvs = [d.get("downloadURL") for d in item.get("distribution") or []
                if (d.get("downloadURL") or "").lower().split("?")[0].endswith(".csv")
                or "csv" in (d.get("mediaType") or d.get("format") or "").lower()]
        csvs = [u for u in csvs if u and u.startswith("https://")]
        if not csvs:
            continue
        for prefix, pattern in MEDICAID_DATASETS.items():
            m = re.search(pattern, title)
            if not m:
                continue
            year = int(m.group("year")) if "year" in m.groupdict() and m.group("year") else 0
            want = years.get(prefix)
            if want is not None and year != want:
                continue
            if prefix not in best or year > best[prefix][0]:
                best[prefix] = (year, csvs[0])
    for prefix, (year, url) in best.items():
        out[f"{prefix}_{year}.csv" if year else f"{prefix}.csv"] = url
    return out


def fetch_medicaid_catalogue(url: str = MEDICAID_CATALOGUE) -> list[dict]:
    req = urllib.request.Request(url, headers={"User-Agent": f"ndcx/{__version__}"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.load(resp)


def register_local(snap_dir: Path, snapshot_date: date) -> dict:
    """Write (or extend) the manifest for every file placed in ``snap_dir`` by hand.

    Returns the manifest plus ``unrecognised``: files that match no source
    pattern, which the build will ignore.
    """
    snap_dir = Path(snap_dir)
    check_licence_free(snap_dir)
    files = read_manifest(snap_dir)["files"] if (snap_dir / MANIFEST).exists() else {}
    known = {p.name for s in SOURCES for p in find_files(snap_dir, s.pattern)}
    for p in sorted(snap_dir.iterdir()):
        if not p.is_file() or p.name == MANIFEST or p.name.endswith(".part"):
            continue
        prev = files.get(p.name, {})
        sha = sha256_file(p)
        if prev.get("sha256") == sha:
            continue
        files[p.name] = {"url": None, "retrieved_at": None, "last_modified": None,
                         "bytes": p.stat().st_size, "sha256": sha}
    manifest = write_manifest(snap_dir, snapshot_date, files)
    manifest["unrecognised"] = sorted(set(files) - known)
    return manifest


def write_manifest(snap_dir: Path, snapshot_date: date, files: dict) -> dict:
    manifest = {"snapshot_date": snapshot_date.isoformat(), "pipeline_version": __version__,
                "files": dict(sorted(files.items()))}
    (Path(snap_dir) / MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def read_manifest(snap_dir: Path) -> dict:
    return json.loads((Path(snap_dir) / MANIFEST).read_text())
