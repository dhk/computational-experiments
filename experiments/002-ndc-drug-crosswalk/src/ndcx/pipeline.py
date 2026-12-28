"""Orchestration: raw snapshot -> bronze -> silver (with SCD2 merges) -> gold."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from . import __version__
from .acquire import read_manifest
from .bronze import build_bronze, partition_loaded
from .gold import build_gold
from .silver import build_silver
from .sources import (
    EXPECTED_FROM,
    SOURCES,
    Source,
    check_licence_free,
    family_of,
    family_tables,
    find_files,
)

log = logging.getLogger("ndcx")


class MissingSourceError(RuntimeError):
    """A source family listed in ``sources.EXPECTED_FROM`` has never been loaded up to this snapshot."""


class InvalidSourceError(MissingSourceError):
    """A file in the snapshot matched a source but could not be read (no member, no header, no rows)."""


class CoverageDropError(MissingSourceError):
    """The condition to ICD-10-CM mapping lost more than ``COVERAGE_DROP_LIMIT`` of its coverage."""


# The ICD-10-CM mapping's guard: gold is refused when a figure below drops by more than this share
# since the last build, unless the drop is allowed with a reason (``allow_coverage_drop`` or the
# environment variable below), which the report keeps.
COVERAGE_DROP_LIMIT = 0.10
ALLOW_COVERAGE_DROP_ENV = "NDCX_ALLOW_COVERAGE_DROP"


# Written last by a build that made gold, and deleted first by every build: bq-load and bq-check
# load nothing unless it names the snapshot asked for and every file still has the checksum it lists.
BUILD_RECORD = "_build.json"
STAGING = ".rebuild-staging"
PREVIOUS = ".rebuild-previous"
LAYERS = ("bronze", "silver", "gold", "ledger")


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


def backfill_ledger(data_root: Path, upto: date, out_root: Path | None = None) -> list[date]:
    """Write the ledger for snapshots built before the ledger existed (each has a build report)."""
    p = paths(out_root or data_root)
    raw = paths(data_root)["raw"]
    done = []
    for report in sorted(p["reports"].glob("*.json")) if p["reports"].exists() else []:
        try:
            when = date.fromisoformat(report.stem)
        except ValueError:
            continue
        snap_dir = raw / report.stem
        if when <= upto and not (p["ledger"] / f"{report.stem}.parquet").exists() \
                and (snap_dir / "manifest.json").exists():
            write_ledger(p["ledger"], when, read_manifest(snap_dir))
            done.append(when)
    if done:
        log.info("ledger: backfilled %s", ", ".join(d.isoformat() for d in done))
    return done


def build_snapshot(data_root: Path, snapshot_date: date, gold: bool = True,
                   workers: int | None = None, expected: dict[str, date] | None = None,
                   out_root: Path | None = None, allow_coverage_drop: str | None = None) -> dict:
    """Build one raw snapshot through bronze and silver, and gold when ``gold``.

    Reads ``data_root``'s raw files and writes the layers under ``out_root`` (default: ``data_root``;
    ``rebuild`` passes its staging folder). Stops with ``InvalidSourceError`` when a file in the
    snapshot matched a source but did not load, before silver can carry an older partition forward.
    Gold is refused (``MissingSourceError``) while a family in ``expected`` (default
    ``sources.EXPECTED_FROM``) has never been loaded up to this snapshot, and (``CoverageDropError``)
    when the condition to ICD-10-CM mapping lost coverage (``coverage_problems``) and the drop was not
    allowed with a reason (``allow_coverage_drop`` or ``NDCX_ALLOW_COVERAGE_DROP``). Only a build that made gold
    writes ``gold/_build.json``; every build deletes it first, so a failed build leaves none.
    """
    p = paths(out_root or data_root)
    snap_dir = paths(data_root)["raw"] / snapshot_date.isoformat()
    check_licence_free(snap_dir)
    manifest = read_manifest(snap_dir)
    if manifest["snapshot_date"] != snapshot_date.isoformat():
        raise ValueError(f"{snap_dir}/manifest.json is for {manifest['snapshot_date']}")
    unlisted = sorted(f.name for f in snap_dir.iterdir()
                      if f.is_file() and f.name != "manifest.json" and f.name not in manifest["files"])
    if unlisted:
        raise ValueError(f"files not in {snap_dir}/manifest.json (run `ndcx register`): {unlisted}")
    (p["gold"] / BUILD_RECORD).unlink(missing_ok=True)  # silver's histories change below: gold no longer matches
    log.info("build %s: bronze", snapshot_date)
    bronze = build_bronze(snap_dir, p["bronze"], snapshot_date, manifest, workers=workers)
    failed = {t: s["failed"] for t, s in bronze.items() if s.get("failed")}
    if failed:
        raise InvalidSourceError(f"build {snapshot_date}: stopped after bronze, a file in raw/{snapshot_date} "
                                 "matched a source but did not load:\n  - "
                                 + "\n  - ".join(f"{t}: {why}" for t, why in sorted(failed.items())))
    present = {t: bool(s.get("loaded")) for t, s in bronze.items()}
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
        report["coverage_guard"] = coverage_guard(
            report["silver"], previous_coverage(data_root, snapshot_date, out_root),
            allow_coverage_drop or os.environ.get(ALLOW_COVERAGE_DROP_ENV))
        guard = report["coverage_guard"]
        if guard["problems"] and not guard["allowed"]:
            raise CoverageDropError(
                f"build {snapshot_date}: gold not built, the condition to ICD-10-CM mapping lost coverage "
                f"since {guard['compared_with']}:\n  - " + "\n  - ".join(guard["problems"])
                + f"\nIf the drop is expected, build again with {ALLOW_COVERAGE_DROP_ENV}='<reason>' "
                "(or --allow-coverage-drop '<reason>'); the report keeps the reason.")
        log.info("build %s: gold", snapshot_date)
        backfill_ledger(data_root, snapshot_date, out_root)
        before = _previous_gold(paths(data_root)["reports"], snapshot_date)
        report["gold"] = build_gold(p["silver"], p["gold"], p["ledger"])
        report["gold_changes"] = gold_changes(before, report["gold"])
        for table, c in report["gold_changes"].items():
            log.info("build %s: gold %s rows %s -> %s", snapshot_date, table, c["before"], c["after"])
    for family, st in report["sources"].items():
        log.info("build %s: source %s %s", snapshot_date, family, st["state"])
    p["reports"].mkdir(parents=True, exist_ok=True)
    out = p["reports"] / f"{snapshot_date.isoformat()}.json"
    out.write_text(json.dumps(report, indent=2, default=str) + "\n")
    if gold:
        write_build_record(out_root or data_root, snapshot_date)
    log.info("build %s: done; report in %s", snapshot_date, out)
    return report


def _sha256(path: Path) -> str:
    sha = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(1 << 20):
            sha.update(chunk)
    return sha.hexdigest()


def build_artifacts(root: Path, snapshot_date: date) -> list[Path]:
    """Every file a load of ``snapshot_date`` can read: its bronze and silver partitions, silver's
    histories and the other cumulative files, and gold."""
    root, snap = Path(root), snapshot_date.isoformat()
    found = set(root.glob(f"bronze/*/{snap}/data.parquet")) | set(root.glob(f"silver/*/{snap}/data.parquet"))
    found |= set(root.glob("silver/*.parquet")) | set(root.glob("gold/*.parquet"))
    return sorted(found)


def older_partitions(root: Path, snapshot_date: date) -> list[Path]:
    """Every bronze and silver per-snapshot partition on disk for a snapshot before ``snapshot_date``."""
    root, found = Path(root), []
    for f in sorted(set(root.glob("bronze/*/*/data.parquet")) | set(root.glob("silver/*/*/data.parquet"))):
        try:
            when = date.fromisoformat(f.parent.name)
        except ValueError:
            continue
        if when < snapshot_date:
            found.append(f)
    return found


def write_build_record(root: Path, snapshot_date: date, older: bool = False) -> Path:
    """``gold/_build.json``: the snapshot this gold was built for, and each loadable file's checksum.

    With ``older`` (only ``rebuild``, which makes every snapshot's partitions from raw with this code),
    it also lists each earlier snapshot's partitions under ``older_partitions``, so ``bq-load
    --all-snapshots`` can reload them with the same checks. A single build leaves them out: it did not
    make them, so it cannot vouch for them."""
    root = Path(root)

    def sums(files):
        return {str(f.relative_to(root)): {"bytes": f.stat().st_size, "sha256": _sha256(f)} for f in files}

    body = {"snapshot_date": snapshot_date.isoformat(), "complete": True, "pipeline_version": __version__,
            "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "artifacts": sums(build_artifacts(root, snapshot_date))}
    if older:
        body["older_partitions"] = sums(older_partitions(root, snapshot_date))
    out = root / "gold" / BUILD_RECORD
    out.write_text(json.dumps(body, indent=2) + "\n")
    return out


def build_record_problems(root: Path, snapshot_date: date, layers=("bronze", "silver", "gold")) -> list[str]:
    """Why the files under ``root`` are not one finished build of ``snapshot_date``: no record (no
    build finished, or one failed after it), a record for another snapshot, or a file added, missing
    or changed since the record was written."""
    root = Path(root)
    rec_path = root / "gold" / BUILD_RECORD
    if not rec_path.exists():
        return [(f"no finished build: gold/{BUILD_RECORD} is missing (the last build failed or none made gold); "
                 f"build {snapshot_date} first")]
    rec = json.loads(rec_path.read_text())
    if rec.get("snapshot_date") != snapshot_date.isoformat() or not rec.get("complete"):
        return [(f"the finished build is for {rec.get('snapshot_date')}, not {snapshot_date}: loading "
                 f"{snapshot_date} would mix its partitions with another build's histories and gold")]
    listed = {k: v for k, v in rec.get("artifacts", {}).items() if k.split("/", 1)[0] in layers}
    on_disk = {str(f.relative_to(root)): f for f in build_artifacts(root, snapshot_date)
               if str(f.relative_to(root)).split("/", 1)[0] in layers}
    problems = [f"{name} was not part of the {snapshot_date} build" for name in sorted(set(on_disk) - set(listed))]
    problems += [f"{name} is gone since the {snapshot_date} build" for name in sorted(set(listed) - set(on_disk))]
    for name in sorted(set(listed) & set(on_disk)):
        f, want = on_disk[name], listed[name]
        if f.stat().st_size != want["bytes"] or _sha256(f) != want["sha256"]:
            problems.append(f"{name} changed since the {snapshot_date} build")
    return problems


def older_partition_problems(root: Path, snapshot_date: date) -> list[str]:
    """Why ``snapshot_date``'s bronze and silver partitions under ``root`` cannot be loaded as part of
    the finished build: no record, a record that is not of a later snapshot, a record from a single
    build (which lists no older partitions), or a partition added, missing or changed since."""
    root = Path(root)
    rec_path = root / "gold" / BUILD_RECORD
    if not rec_path.exists():
        return [f"no finished build: gold/{BUILD_RECORD} is missing; rebuild first"]
    rec = json.loads(rec_path.read_text())
    built = rec.get("snapshot_date")
    if not rec.get("complete") or not built or date.fromisoformat(built) <= snapshot_date:
        return [f"the finished build is for {built}: only earlier snapshots' partitions load with it"]
    if "older_partitions" not in rec:
        return [(f"the finished build of {built} was a single build, so it lists no partitions of "
                 f"{snapshot_date}; run `ndcx rebuild` to make and record every snapshot's partitions")]
    snap = snapshot_date.isoformat()
    listed = {k: v for k, v in rec["older_partitions"].items() if k.split("/")[2] == snap}
    on_disk = {str(f.relative_to(root)): f for f in older_partitions(root, date.fromisoformat(built))
               if f.parent.name == snap}
    problems = [f"{name} was not part of the {built} rebuild" for name in sorted(set(on_disk) - set(listed))]
    problems += [f"{name} is gone since the {built} rebuild" for name in sorted(set(listed) - set(on_disk))]
    for name in sorted(set(listed) & set(on_disk)):
        f, want = on_disk[name], listed[name]
        if f.stat().st_size != want["bytes"] or _sha256(f) != want["sha256"]:
            problems.append(f"{name} changed since the {built} rebuild")
    return problems


def recorded_older_snapshots(root: Path) -> list[date]:
    """The earlier snapshots whose partitions the finished build's record lists (empty after a single build)."""
    rec_path = Path(root) / "gold" / BUILD_RECORD
    if not rec_path.exists():
        return []
    rec = json.loads(rec_path.read_text())
    return sorted({date.fromisoformat(k.split("/")[2]) for k in rec.get("older_partitions", {})})


def _silver(*args):
    log.info("build %s: silver", args[2])
    return build_silver(*args)


def raw_snapshots(data_root: Path) -> list[date]:
    raw = paths(data_root)["raw"]
    return sorted(date.fromisoformat(d.name) for d in raw.iterdir()
                  if d.is_dir() and (d / "manifest.json").exists()) if raw.exists() else []


def last_loaded(bronze_root: Path, table: str, snapshot_date: date) -> date | None:
    """The newest snapshot, up to ``snapshot_date``, whose bronze partition of ``table`` loaded
    (``bronze.partition_loaded``: a ``_loaded.json`` beside the file, with rows)."""
    folder = Path(bronze_root) / table
    found = []
    for d in folder.iterdir() if folder.exists() else []:
        try:
            when = date.fromisoformat(d.name)
        except ValueError:
            continue
        if when <= snapshot_date and partition_loaded(d) is not None:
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


def _raw_table(snap_dir: Path, source: Source) -> str | None:
    """Why ``source`` cannot load from this raw snapshot (no file, unreadable zip, no member), or None."""
    files = find_files(snap_dir, source.pattern)
    if not files:
        return f"no file matching {source.pattern}"
    if source.member is None:
        return None
    for f in files:
        try:
            with zipfile.ZipFile(f) as zf:
                if not any(re.fullmatch(source.member, n) for n in zf.namelist()):
                    return f"{f.name} has no member matching {source.member!r}"
        except zipfile.BadZipFile:
            return f"{f.name} is not a readable zip"
    return None


def rebuild_problems(data_root: Path, expected: dict[str, date] | None = None) -> list[str]:
    """Everything a rebuild would trip over, found from raw alone before anything is built or moved.

    Raw must hold at least one snapshot with a manifest. Each file a snapshot has must have the
    member its source reads. Each table of an expected family (``sources.EXPECTED_FROM``) must have
    a usable file in some snapshot up to the newest, so one of CMS's two ASP files is not enough.
    Headers and rows are checked by the build itself, in staging, before anything replaces the
    current layers.
    """
    expected = EXPECTED_FROM if expected is None else expected
    raw = paths(data_root)["raw"]
    snaps = raw_snapshots(data_root)
    if not snaps:
        return [f"{raw} has no snapshot with a manifest.json: nothing to rebuild from"]
    problems = []
    usable: dict[str, list[date]] = {s.table: [] for s in SOURCES}
    for snap in snaps:
        for source in SOURCES:
            why = _raw_table(raw / snap.isoformat(), source)
            if why is None:
                usable[source.table].append(snap)
            elif not why.startswith("no file"):
                problems.append(f"raw/{snap}: {source.table}: {why}")
    upto = snaps[-1]
    for source in SOURCES:
        due = expected.get(source.family)
        if due is not None and due <= upto and not usable[source.table]:
            problems.append(f"{source.table} ({source.family}) is expected from {due} but no raw snapshot up to "
                            f"{upto} has a usable file ({source.pattern})")
    return problems


def _report_candidates(data_root: Path, snapshot_date: date, out_root: Path | None) -> list[Path]:
    """Reports to compare a build with: this snapshot's last build, then earlier snapshots, newest first.

    A rebuild writes its reports in staging (``out_root``), so the earlier snapshots it just built
    come before the shared folder's own reports.
    """
    dirs = [paths(out_root)["reports"]] if out_root else []
    dirs.append(paths(data_root)["reports"])
    same = paths(data_root)["reports"] / f"{snapshot_date.isoformat()}.json"
    out = [same] if same.exists() else []
    for d in dirs:
        if not d.exists():
            continue
        earlier = []
        for f in d.glob("*.json"):
            try:
                when = date.fromisoformat(f.stem)
            except ValueError:
                continue
            if when < snapshot_date:
                earlier.append((when, f))
        out += [f for _, f in sorted(earlier, reverse=True)]
    return out


def previous_coverage(data_root: Path, snapshot_date: date, out_root: Path | None = None) -> dict | None:
    """The last built mapping's coverage (silver ``icd10cm_map``) with the snapshot it came from."""
    for f in _report_candidates(data_root, snapshot_date, out_root):
        cov = (json.loads(f.read_text()).get("silver") or {}).get("icd10cm_map")
        if cov and "skipped" not in cov:
            return {"snapshot_date": f.stem, **cov}
    return None


def _coverage_figures(cov: dict) -> dict[str, int]:
    figures = {"conditions with their own ICD-10-CM codes": cov.get("conditions_with_own_codes")}
    for src, n in (cov.get("terms_with_icd10cm") or {}).items():
        figures[f"{src} terms with an ICD-10-CM xref"] = n
    return {k: v for k, v in figures.items() if isinstance(v, int)}


def coverage_problems(before: dict | None, after: dict | None, limit: float = COVERAGE_DROP_LIMIT) -> list[str]:
    """What the guard stops on: a mapping that was built but has no rows, or a figure that fell by more than ``limit``."""
    if not after or "skipped" in after:
        return []
    problems = []
    if after.get("rows") == 0:
        problems.append("the mapping was built but has no rows")
    if before:
        now = _coverage_figures(after)
        for name, b in _coverage_figures(before).items():
            a = now.get(name)
            if b and a is not None and a < b * (1 - limit):
                problems.append(f"{name}: {b:,} -> {a:,} ({(a - b) / b:+.1%})")
    return problems


def coverage_guard(silver: dict, before: dict | None, allowed: str | None) -> dict:
    """The guard's record for the report: what it compared with, what it found, and any reason given."""
    after = silver.get("icd10cm_map")
    return {"compared_with": (before or {}).get("snapshot_date"),
            "problems": coverage_problems(before, after),
            "allowed": (allowed or "").strip() or None,
            "limit": COVERAGE_DROP_LIMIT}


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


def rebuild(data_root: Path, expected: dict[str, date] | None = None,
            allow_coverage_drop: str | None = None) -> list[dict]:
    """Rebuild bronze, silver, the ledger and gold from every raw snapshot, oldest first.

    Raw is checked first (``rebuild_problems``). The layers are then built in ``<data>/.rebuild-staging``
    and replace the current ones only when every snapshot built and the newest made gold; a failure
    leaves the current layers, reports and build record as they were.
    """
    root = Path(data_root)
    problems = rebuild_problems(root, expected)
    if problems:
        raise MissingSourceError("rebuild: nothing changed, raw is not complete:\n  - " + "\n  - ".join(problems))
    snaps = raw_snapshots(root)
    stage = root / STAGING
    if stage.exists():  # left by a rebuild that stopped; everything in it is derived from raw
        shutil.rmtree(stage)
    stage.mkdir()
    try:
        reports = [build_snapshot(root, d, gold=(d == snaps[-1]), expected=expected, out_root=stage,
                                  allow_coverage_drop=allow_coverage_drop)
                   for d in snaps]
        if build_record_problems(stage, snaps[-1]):
            raise MissingSourceError(f"rebuild: nothing changed, the staged build of {snaps[-1]} did not finish")
        write_build_record(stage, snaps[-1], older=True)  # every partition came from this rebuild
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    promote(root, stage)
    return reports


def promote(root: Path, stage: Path) -> None:
    """Swap the staged layers in. Each layer moves by rename, so a crash part-way leaves every old
    layer either in place or in ``.rebuild-previous``; put those back by hand and rebuild again."""
    root, stage = Path(root), Path(stage)
    old = root / PREVIOUS
    if old.exists():
        shutil.rmtree(old)
    old.mkdir()
    for layer in LAYERS:
        if (root / layer).exists():
            (root / layer).rename(old / layer)
        if (stage / layer).exists():
            (stage / layer).rename(root / layer)
    reports = root / "reports"
    reports.mkdir(exist_ok=True)
    for f in sorted((stage / "reports").glob("*.json")):
        f.replace(reports / f.name)
    shutil.rmtree(stage)
    shutil.rmtree(old)
    log.info("rebuild: staged layers now in %s", root)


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
    cov = report["silver"].get("icd10cm_map")
    if cov:
        out["icd10cm_map"] = cov if "skipped" in cov else {
            k: cov.get(k) for k in ("conditions", "conditions_with_own_codes", "conditions_with_any_code",
                                    "conditions_coded_by_both", "terms_with_icd10cm")}
    guard = report.get("coverage_guard") or {}
    if guard.get("problems") and guard.get("allowed"):
        out["coverage_drop_allowed"] = {"reason": guard["allowed"], "problems": guard["problems"]}
    return out
