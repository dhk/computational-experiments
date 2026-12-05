"""Orchestration: raw snapshot -> bronze -> silver (with SCD2 merges) -> gold."""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

from .acquire import read_manifest
from .bronze import build_bronze
from .gold import build_gold
from .silver import build_silver
from .sources import check_licence_free


def paths(data_root: Path) -> dict[str, Path]:
    root = Path(data_root)
    return {k: root / k for k in ("raw", "bronze", "silver", "gold", "reports")}


def build_snapshot(data_root: Path, snapshot_date: date, gold: bool = True) -> dict:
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
    bronze = build_bronze(snap_dir, p["bronze"], snapshot_date, manifest)
    present = {t: s.get("present", False) and not s.get("member_not_found") for t, s in bronze.items()}
    report = {
        "snapshot_date": snapshot_date.isoformat(),
        "manifest": manifest,
        "bronze": bronze,
        "silver": build_silver(p["bronze"], p["silver"], snapshot_date, present),
    }
    if gold:
        report["gold"] = build_gold(p["silver"], p["gold"])
    p["reports"].mkdir(parents=True, exist_ok=True)
    (p["reports"] / f"{snapshot_date.isoformat()}.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
    return report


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
