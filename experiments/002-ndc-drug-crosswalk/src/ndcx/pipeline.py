"""Orchestration: raw snapshot -> bronze -> silver (with SCD2 merges) -> gold."""

from __future__ import annotations

import json
import logging
import shutil
from datetime import date
from pathlib import Path

from .acquire import read_manifest
from .bronze import build_bronze
from .gold import build_gold
from .silver import build_silver
from .sources import check_licence_free

log = logging.getLogger("ndcx")


def paths(data_root: Path) -> dict[str, Path]:
    root = Path(data_root)
    return {k: root / k for k in ("raw", "bronze", "silver", "gold", "reports")}


def build_snapshot(data_root: Path, snapshot_date: date, gold: bool = True,
                   workers: int | None = None) -> dict:
    p = paths(data_root)
    snap_dir = p["raw"] / snapshot_date.isoformat()
    check_licence_free(snap_dir)
    manifest = read_manifest(snap_dir)
    if manifest["snapshot_date"] != snapshot_date.isoformat():
        raise ValueError(f"{snap_dir}/manifest.json is for {manifest['snapshot_date']}")
    unlisted = sorted(f.name for f in snap_dir.iterdir()
                      if f.is_file() and f.name != "manifest.json" and f.name not in manifest["files"])
    if unlisted:
        raise ValueError(f"files not in {snap_dir}/manifest.json (run `ndcx register`): {unlisted}")
    log.info("build %s: bronze", snapshot_date)
    bronze = build_bronze(snap_dir, p["bronze"], snapshot_date, manifest, workers=workers)
    present = {t: s.get("present", False) and not s.get("member_not_found") for t, s in bronze.items()}
    report = {
        "snapshot_date": snapshot_date.isoformat(),
        "manifest": manifest,
        "bronze": bronze,
        "silver": _silver(p["bronze"], p["silver"], snapshot_date, present),
    }
    if gold:
        log.info("build %s: gold", snapshot_date)
        report["gold"] = build_gold(p["silver"], p["gold"])
    p["reports"].mkdir(parents=True, exist_ok=True)
    out = p["reports"] / f"{snapshot_date.isoformat()}.json"
    out.write_text(json.dumps(report, indent=2, default=str) + "\n")
    log.info("build %s: done; report in %s", snapshot_date, out)
    return report


def _silver(*args):
    log.info("build %s: silver", args[2])
    return build_silver(*args)


def raw_snapshots(data_root: Path) -> list[date]:
    raw = paths(data_root)["raw"]
    return sorted(date.fromisoformat(d.name) for d in raw.iterdir()
                  if d.is_dir() and (d / "manifest.json").exists()) if raw.exists() else []


def rebuild(data_root: Path) -> list[dict]:
    """Rebuild bronze, silver and gold from every raw snapshot, oldest first."""
    p = paths(data_root)
    for layer in ("bronze", "silver", "gold"):
        target = p[layer]
        if target.exists():
            assert target.name == layer and target.parent == Path(data_root)
            shutil.rmtree(target)
    snaps = raw_snapshots(data_root)
    return [build_snapshot(data_root, d, gold=(d == snaps[-1])) for d in snaps]


def summary(report: dict) -> dict:
    """The parts of a build report worth reading first: row counts and column surprises per source."""
    bronze = {}
    for table, s in report["bronze"].items():
        if not s.get("present"):
            bronze[table] = "absent"
            continue
        entry = {"rows": s["rows"], "seconds": s.get("seconds")}
        for k in ("short_rows", "long_rows", "latin1_lines", "header_not_found", "member_not_found"):
            if s.get(k):
                entry[k] = s[k]
        for k in ("missing_columns", "unexpected_columns"):
            found = {m: cols for m, cols in (s.get(k) or {}).items() if cols}
            if found:
                entry[k] = found
        bronze[table] = entry
    out = {"snapshot_date": report["snapshot_date"], "bronze": bronze,
           "silver_rows": report["silver"]["tables"],
           "rejects_by_reason": report["silver"].get("rejects_by_reason", {}),
           "histories": report["silver"].get("histories", {})}
    if "gold" in report:
        out["gold_rows"] = report["gold"]
    return out
