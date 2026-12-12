"""``version.json``: which data and which code a rendered map was built from (#33).

``render`` and ``publish`` write it beside index.html. The page reads it for the About panel and
keeps it on ``window.FCC_VERSION``, so later features (SQL for the current filters, #36) can pin
the snapshot the map shows. ``publish`` prints the same block, so the dry run shows what goes live.
"""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path

SCHEMA = 1
REPO_URL = "https://github.com/dhk/computational-experiments"
# The FCC posts the ASR and ULS complete files weekly, so two missed weeks is when the map is stale.
STALE_AFTER_DAYS = 14


def _git(repo_dir: Path, *args: str) -> str | None:
    try:
        out = subprocess.run(["git", "-C", str(repo_dir), *args], capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.stdout.strip()


def code_info(repo_dir: Path, path: Path | None = None) -> dict | None:
    """The commit the map is rendered from. ``dirty`` is True when tracked files under ``path`` (the
    experiment folder) differ from that commit, so a map drawn from uncommitted code says so.
    ``branch`` is None on a detached checkout, which is how lobster publishes."""
    sha = _git(repo_dir, "rev-parse", "HEAD")
    if not sha:
        return None
    branch = _git(repo_dir, "rev-parse", "--abbrev-ref", "HEAD")
    status = _git(repo_dir, "status", "--porcelain", "--untracked-files=no", "--", str(path or repo_dir))
    return {"commit": sha, "short": sha[:7], "commit_date": _git(repo_dir, "log", "-1", "--format=%cI", "HEAD"),
            "branch": None if branch in (None, "HEAD") else branch,
            "dirty": bool(status) if status is not None else None, "url": f"{REPO_URL}/commit/{sha}"}


def downloaded_at(snap_dir: Path) -> str | None:
    """When the FCC files of a raw snapshot were downloaded: the last ``retrieved_at`` in its
    manifest. None when the snapshot was registered by hand or has no manifest."""
    p = Path(snap_dir) / "manifest.json"
    if not p.exists():
        return None
    try:
        files = json.loads(p.read_text()).get("files", {})
    except (OSError, ValueError):
        return None
    times = [f.get("retrieved_at") for f in files.values() if isinstance(f, dict) and f.get("retrieved_at")]
    return max(times) if times else None


def _iso(d) -> str | None:
    if d is None:
        return None
    return d.isoformat() if isinstance(d, date) else str(d)


def build(towers: dict, beams: dict, index: dict | None = None, grids: dict | None = None,
          data_root: Path | None = None, uls_snapshot: date | str | None = None,
          code: dict | None = None, now: datetime | None = None) -> dict:
    """The version record. ``index`` is the beam index from ``site.split_beams``, for the antenna,
    path and site counts the page draws; without it the counts come from ``beams``."""
    tm = towers.get("meta", {})
    synthetic = bool(tm.get("synthetic") or beams.get("meta", {}).get("synthetic"))
    asr_snap = _iso(tm.get("snapshot_date"))
    uls_snap = _iso(uls_snapshot)
    raw = Path(data_root) if data_root else None
    im = (index or {}).get("meta", {})
    if index is None:
        ant_t = beams.get("ant", {}).get("tower", [])
        path_t = beams.get("path", {}).get("tower", [])
        im = {"antennas": sum(t >= 0 for t in ant_t), "paths": sum(t >= 0 for t in path_t),
              "sites": len((beams.get("sites") or {}).get("lat", []))}
    grid_snap = _iso((grids or {}).get("meta", {}).get("snapshot_date"))
    return {
        "schema": SCHEMA,
        "rendered_at": (now or datetime.now(UTC)).isoformat(timespec="seconds"),
        "synthetic": synthetic,
        "stale_after_days": STALE_AFTER_DAYS,
        "data": {
            "asr": {"snapshot_date": asr_snap, "source": tm.get("source"),
                    "downloaded_at": None if synthetic or not (raw and asr_snap)
                    else downloaded_at(raw / "raw" / asr_snap)},
            "uls": None if not uls_snap else {
                "snapshot_date": uls_snap, "source": beams.get("meta", {}).get("source"),
                "downloaded_at": None if synthetic or not raw else downloaded_at(raw / "uls" / "raw" / uls_snap)},
            "grid": None if not grid_snap else {"snapshot_date": grid_snap},
            # The ASR towers and ULS licences should come from the same FCC week (#35); False flags a mix.
            "same_snapshot": None if not uls_snap else uls_snap == asr_snap,
        },
        "counts": {"structures": tm.get("count", len(towers.get("reg", []))),
                   "antennas": im.get("antennas", 0), "paths": im.get("paths", 0), "sites": im.get("sites", 0)},
        "code": None if synthetic and code is None else code,
    }


def tag(v: dict) -> str:
    """The short version tag, e.g. ``2026-11-29 · a1b2c3d``."""
    if v.get("synthetic"):
        return "synthetic sample"
    parts = [v["data"]["asr"].get("snapshot_date") or "undated"]
    if v.get("code"):
        parts.append(v["code"]["short"] + ("+dirty" if v["code"].get("dirty") else ""))
    return " · ".join(parts)


def lines(v: dict) -> list[str]:
    """The block ``render`` and ``publish`` print."""
    d, c, n = v["data"], v.get("code"), v["counts"]
    out = [f"version {tag(v)}"]
    for key, label in (("asr", "ASR"), ("uls", "ULS")):
        s = d.get(key)
        if s:
            # #74: a missing download time is left out; the snapshot date still says how current it is.
            got = "" if v.get("synthetic") or not s.get("downloaded_at") else f", downloaded {s['downloaded_at']}"
            out.append(f"  {label} snapshot {s['snapshot_date']}{got}")
    if d.get("grid"):
        out.append(f"  density grid on snapshot {d['grid']['snapshot_date']}")
    if d.get("same_snapshot") is False:
        out.append("  warning: ASR and ULS snapshots differ")
    out.append(f"  {n['structures']} structures, {n['antennas']} antennas, {n['paths']} microwave paths, "
               f"{n['sites']} licence sites")
    if c:
        out.append(f"  code {c['short']} ({c.get('commit_date') or 'date unknown'}, "
                   f"{c.get('branch') or 'detached'}{', DIRTY' if c.get('dirty') else ''})")
    out.append(f"  rendered {v['rendered_at']}")
    return out
