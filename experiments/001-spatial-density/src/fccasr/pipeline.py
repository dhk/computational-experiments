"""Orchestration: raw snapshot -> bronze -> silver (with SCD2 merges) -> gold."""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

from . import memtrace
from .acquire import read_manifest
from .bronze import Suppressions, build_bronze
from .gold import build_gold
from .release import build_code
from .silver import build_silver


def paths(data_root: Path) -> dict[str, Path]:
    root = Path(data_root)
    return {k: root / k for k in ("raw", "bronze", "silver", "gold", "reports")}


def build_snapshot(data_root: Path, snapshot_date: date, suppressions: Path | None = None,
                   backfill: bool = True, gold: bool = True) -> dict:
    p = paths(data_root)
    snap_dir = p["raw"] / snapshot_date.isoformat()
    manifest = read_manifest(snap_dir)
    if manifest["snapshot_date"] != snapshot_date.isoformat():
        raise ValueError(f"{snap_dir}/manifest.json is for {manifest['snapshot_date']}")
    code = build_code()  # the transform commit, for the report, the memory trace and the release manifest (#66)
    with memtrace.run(p["reports"] / f"{snapshot_date.isoformat()}.memory.tsv",
                      (code or {}).get("commit")) as memory:
        report = {"snapshot_date": snapshot_date.isoformat(), "manifest": manifest}
        with memtrace.step("asr-bronze"):
            report["bronze"] = build_bronze(snap_dir, p["bronze"], snapshot_date, manifest,
                                            Suppressions.load(suppressions))
        with memtrace.step("asr-silver"):
            report["silver"] = build_silver(p["bronze"], p["silver"], snapshot_date, backfill)
        if gold:
            with memtrace.step("asr-gold"):
                report["gold"] = build_gold(p["silver"], p["gold"])
    if memory:
        report["memory"] = memory
    report["code"] = code
    p["reports"].mkdir(parents=True, exist_ok=True)
    (p["reports"] / f"{snapshot_date.isoformat()}.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
    return report


def raw_snapshots(data_root: Path) -> list[date]:
    raw = paths(data_root)["raw"]
    return sorted(date.fromisoformat(d.name) for d in raw.iterdir()
                  if d.is_dir() and (d / "manifest.json").exists()) if raw.exists() else []


def rebuild(data_root: Path, **kwargs) -> list[dict]:
    """Rebuild bronze, silver and gold from every raw snapshot, oldest first."""
    p = paths(data_root)
    snaps = raw_snapshots(data_root)
    if not snaps:
        # Refuse before deleting anything: a wrong --data would otherwise wipe built layers
        # and quietly rebuild nothing.
        raise SystemExit(f"no raw snapshots under {p['raw']} (each needs <date>/manifest.json); "
                         "check --data. Nothing was deleted.")
    for layer in ("bronze", "silver", "gold"):
        target = p[layer]
        if target.exists():
            assert target.name == layer and target.parent == Path(data_root)
            shutil.rmtree(target)
    reports = [build_snapshot(data_root, d, gold=(d == snaps[-1]), **kwargs) for d in snaps]
    return reports
