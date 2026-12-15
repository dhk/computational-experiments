"""Orchestration: raw snapshot -> bronze -> silver (with SCD2 merges) -> gold."""

from __future__ import annotations

import json
import logging
import shutil
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from .acquire import read_manifest
from .bronze import build_bronze
from .gold import build_gold
from .silver import build_silver
from .sources import (
    EXPECTED_FROM,
    check_licence_free,
    family_of,
    family_patterns,
    family_tables,
    find_files,
)

log = logging.getLogger("ndcx")


class MissingSourceError(RuntimeError):
    """A source family listed in ``sources.EXPECTED_FROM`` has never been loaded up to this snapshot."""


def paths(data_root: Path) -> dict[str, Path]:
    root = Path(data_root)
    return {k: root / k for k in ("raw", "bronze", "silver", "gold", "reports", "ledger")}


LEDGER_SCHEMA = pa.schema([
    ("snapshot_date", pa.date32()), ("family", pa.string()), ("file", pa.string()), ("sha256", pa.string()),
    ("bytes", pa.int64()), ("url", pa.string()), ("retrieved_at", pa.string()), ("last_modified", pa.string()),
])


def write_ledger(ledger_root: Path, snapshot_date: date, manifest: dict) -> Path:
    """Record that ``snapshot_date`` was built, with every file its manifest lists.

    One row per file, or one row with no file for a snapshot built from an empty manifest, so gold
    knows every snapshot that was built even when none of its files changed anything. The rows come
    from the manifest alone (no build time), so a rebuild writes the same ledger.
    """
    rows = []
    for name, meta in sorted((manifest.get("files") or {}).items()):
        meta = meta or {}
        rows.append({"snapshot_date": snapshot_date, "family": family_of(name), "file": name,
                     "sha256": meta.get("sha256"), "bytes": meta.get("bytes"), "url": meta.get("url"),
                     "retrieved_at": meta.get("retrieved_at"), "last_modified": meta.get("last_modified")})
    if not rows:
        rows.append({"snapshot_date": snapshot_date, **{f: None for f in LEDGER_SCHEMA.names[1:]}})
    ledger_root = Path(ledger_root)
    ledger_root.mkdir(parents=True, exist_ok=True)
    out = ledger_root / f"{snapshot_date.isoformat()}.parquet"
    pq.write_table(pa.Table.from_pylist(rows, schema=LEDGER_SCHEMA), out)
    return out


def backfill_ledger(data_root: Path, upto: date) -> list[date]:
    """Write the ledger for snapshots built before the ledger existed (each has a build report)."""
    p = paths(data_root)
    done = []
    for report in sorted(p["reports"].glob("*.json")) if p["reports"].exists() else []:
        try:
            when = date.fromisoformat(report.stem)
        except ValueError:
            continue
        snap_dir = p["raw"] / report.stem
        if when <= upto and not (p["ledger"] / f"{report.stem}.parquet").exists() \
                and (snap_dir / "manifest.json").exists():
            write_ledger(p["ledger"], when, read_manifest(snap_dir))
            done.append(when)
    if done:
        log.info("ledger: backfilled %s", ", ".join(d.isoformat() for d in done))
    return done


def build_snapshot(data_root: Path, snapshot_date: date, gold: bool = True,
                   workers: int | None = None, expected: dict[str, date] | None = None) -> dict:
    """Build one raw snapshot through bronze and silver, and gold when ``gold``.

    Gold is refused (``MissingSourceError``) while a family in ``expected`` (default
    ``sources.EXPECTED_FROM``) has never been loaded up to this snapshot.
    """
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
    write_ledger(p["ledger"], snapshot_date, manifest)
    report["sources"] = source_status(p["bronze"], snapshot_date, expected)
    if gold:
        missing = missing_expected(p["bronze"], snapshot_date, expected)
        if missing:
            raise MissingSourceError(f"build {snapshot_date}: gold not built, an expected source is missing:\n  - "
                                     + "\n  - ".join(missing))
        log.info("build %s: gold", snapshot_date)
        backfill_ledger(data_root, snapshot_date)
        before = _previous_gold(p["reports"], snapshot_date)
        report["gold"] = build_gold(p["silver"], p["gold"], p["ledger"])
        report["gold_changes"] = gold_changes(before, report["gold"])
        for table, c in report["gold_changes"].items():
            log.info("build %s: gold %s rows %s -> %s", snapshot_date, table, c["before"], c["after"])
    for family, st in report["sources"].items():
        log.info("build %s: source %s %s", snapshot_date, family, st["state"])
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


def last_loaded(bronze_root: Path, table: str, snapshot_date: date) -> date | None:
    """The newest snapshot, up to ``snapshot_date``, whose bronze partition of ``table`` exists."""
    folder = Path(bronze_root) / table
    found = []
    for d in folder.iterdir() if folder.exists() else []:
        try:
            when = date.fromisoformat(d.name)
        except ValueError:
            continue
        if when <= snapshot_date and (d / "data.parquet").exists():
            found.append(when)
    return max(found) if found else None


def source_status(bronze_root: Path, snapshot_date: date, expected: dict[str, date] | None = None) -> dict:
    """Per file family: when each of its bronze tables was last loaded, and whether it is expected.

    ``state`` is ``loaded`` (every table has a partition up to this snapshot), ``missing`` (expected
    by now and at least one table never loaded), or ``not loaded`` (not expected yet).
    """
    expected = EXPECTED_FROM if expected is None else expected
    out = {}
    for family, tables in family_tables().items():
        loaded = {t: last_loaded(bronze_root, t, snapshot_date) for t in tables}
        due = expected.get(family)
        if all(loaded.values()):
            state = "loaded"
        elif due is not None and due <= snapshot_date:
            state = "missing"
        else:
            state = "not loaded"
        out[family] = {"state": state, "expected_from": due.isoformat() if due else None,
                       "last_loaded": {t: (d.isoformat() if d else None) for t, d in loaded.items()}}
    return out


def missing_expected(bronze_root: Path, snapshot_date: date, expected: dict[str, date] | None = None) -> list[str]:
    """One line per expected family that bronze has never loaded up to ``snapshot_date``."""
    lines = []
    for family, s in source_status(bronze_root, snapshot_date, expected).items():
        if s["state"] == "missing":
            never = [t for t, d in s["last_loaded"].items() if d is None]
            lines.append(f"{family} is expected from {s['expected_from']} but was never loaded up to "
                         f"{snapshot_date} (no bronze {', '.join(never)}); download it into the shared "
                         f"data folder with `ndcx acquire --source {family}`")
    return lines


def raw_missing_expected(data_root: Path, upto: date, expected: dict[str, date] | None = None) -> list[str]:
    """Expected families with no file in any raw snapshot up to ``upto``: a rebuild could only make them empty."""
    expected = EXPECTED_FROM if expected is None else expected
    raw = paths(data_root)["raw"]
    snaps = [s for s in raw_snapshots(data_root) if s <= upto]
    lines = []
    for family, due in sorted(expected.items()):
        if due > upto:
            continue
        patterns = family_patterns().get(family, [])
        if not any(find_files(raw / s.isoformat(), pat) for s in snaps for pat in patterns):
            lines.append(f"{family} is expected from {due} but no raw snapshot up to {upto} has its file "
                         f"({', '.join(patterns)})")
    return lines


def gold_changes(before: dict | None, after: dict) -> dict:
    """Gold tables whose row count changed since ``before`` (an earlier build's ``gold`` counts)."""
    before = before or {}
    out = {}
    for table in sorted(set(before) | set(after)):
        b, a = before.get(table), after.get(table)
        if b != a:
            out[table] = {"before": b, "after": a}
    return out


def _previous_gold(reports: Path, snapshot_date: date) -> dict | None:
    """Gold counts from this snapshot's last build, or else the newest earlier snapshot's."""
    if not reports.exists():
        return None
    same = reports / f"{snapshot_date.isoformat()}.json"
    candidates = [same] if same.exists() else []
    earlier = []
    for f in reports.glob("*.json"):
        try:
            when = date.fromisoformat(f.stem)
        except ValueError:
            continue
        if when < snapshot_date:
            earlier.append((when, f))
    candidates += [f for _, f in sorted(earlier, reverse=True)]
    for f in candidates:
        gold = json.loads(f.read_text()).get("gold")
        if gold:
            return gold
    return None


def rebuild(data_root: Path, expected: dict[str, date] | None = None) -> list[dict]:
    """Rebuild bronze, silver, the ledger and gold from every raw snapshot, oldest first."""
    p = paths(data_root)
    snaps = raw_snapshots(data_root)
    missing = raw_missing_expected(data_root, snaps[-1], expected) if snaps else []
    if missing:  # checked before anything is deleted
        raise MissingSourceError("rebuild: nothing deleted, an expected source has no raw file:\n  - "
                                 + "\n  - ".join(missing))
    for layer in ("bronze", "silver", "gold", "ledger"):
        target = p[layer]
        if target.exists():
            assert target.name == layer and target.parent == Path(data_root)
            shutil.rmtree(target)
    return [build_snapshot(data_root, d, gold=(d == snaps[-1]), expected=expected) for d in snaps]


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
    if "sources" in report:
        out["sources"] = {f: s["state"] for f, s in report["sources"].items()}
    if "gold" in report:
        out["gold_rows"] = report["gold"]
    if "gold_changes" in report:
        out["gold_changes"] = report["gold_changes"]
    return out
