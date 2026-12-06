"""Bronze: every NIC column as delivered text, with lineage.

One Parquet file per table per snapshot: ``bronze/<table>/<date>.parquet``.
Nothing is corrected here except surrounding whitespace, and empty strings
become null. Each file's header is kept as published (normalised only for case,
a byte-order mark and a leading ``#``), so a column the Fed adds later is kept
without a code change. Rows with more fields than the header keep the surplus
in ``_extra_fields``; rows with fewer are padded with nulls. Both are counted.
"""

from __future__ import annotations

import csv
import io
import zipfile
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from .schema import BRONZE_TABLES, FAMILIES, LINEAGE, normalise_header

ENCODINGS = ("utf-8-sig", "cp1252", "latin-1")


def read_text(path: Path) -> tuple[str, str, str]:
    """Return (member name, decoded text, encoding) for a .csv or a zip holding one CSV."""
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            members = [n for n in z.namelist() if n.lower().endswith((".csv", ".txt"))]
            if len(members) != 1:
                raise ValueError(f"{path.name}: expected one CSV inside, found {members or z.namelist()}")
            name, raw = members[0], z.read(members[0])
    else:
        name, raw = path.name, path.read_bytes()
    for enc in ENCODINGS:
        try:
            return name, raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise AssertionError("latin-1 decodes any byte string")


def parse_file(path: Path) -> tuple[list[str], list[dict], dict]:
    member, text, encoding = read_text(path)
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header_raw = next(reader)
    except StopIteration:
        raise ValueError(f"{path.name}: empty file") from None
    header = [normalise_header(h) for h in header_raw]
    if len(set(header)) != len(header):
        raise ValueError(f"{path.name}: duplicate columns after normalising: {header}")
    rows, long_rows, short_rows = [], 0, 0
    for line_no, fields in enumerate(reader, start=2):
        if not fields or all(not f.strip() for f in fields):
            continue
        vals = [f.strip() or None for f in fields]
        extra = None
        if len(vals) > len(header):
            long_rows += 1
            extra = "|".join(v or "" for v in vals[len(header):])
            vals = vals[: len(header)]
        elif len(vals) < len(header):
            short_rows += 1
            vals += [None] * (len(header) - len(vals))
        row = dict(zip(header, vals))
        row["source_line"] = line_no
        row["_extra_fields"] = extra
        rows.append(row)
    stats = {"member": member, "encoding": encoding, "columns": header, "rows": len(rows),
             "rows_with_extra_fields": long_rows, "rows_with_missing_fields": short_rows}
    return header, rows, stats


def build_bronze(snap_dir: Path, bronze_root: Path, snapshot_date: date, manifest: dict) -> dict:
    snap = snapshot_date.isoformat()
    per_table: dict[str, list[pa.Table]] = {t: [] for t in BRONZE_TABLES}
    report = {}
    for fam in FAMILIES:
        meta = manifest["files"][fam.key]
        header, rows, stats = parse_file(Path(snap_dir) / meta["file"])
        clash = set(header) & set(LINEAGE)
        if clash:
            raise ValueError(f"{meta['file']}: source columns collide with lineage columns {clash}")
        cols = {c: pa.array([r[c] for r in rows], pa.string()) for c in header}
        n = len(rows)
        lineage = {
            "snapshot_date": pa.array([snapshot_date] * n, pa.date32()),
            "nic_file": pa.array([fam.nic_file] * n, pa.string()),
            "source_file": pa.array([meta["file"]] * n, pa.string()),
            "source_sha256": pa.array([meta["sha256"]] * n, pa.string()),
            "source_line": pa.array([r["source_line"] for r in rows], pa.int64()),
            "_extra_fields": pa.array([r["_extra_fields"] for r in rows], pa.string()),
        }
        per_table[fam.table].append(pa.table({**lineage, **cols}))
        report[fam.key] = stats
    out = {}
    for table, parts in per_table.items():
        merged = pa.concat_tables(parts, promote_options="default")
        target = Path(bronze_root) / table / f"{snap}.parquet"
        target.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(merged, target)
        out[table] = {"rows": merged.num_rows, "path": str(target)}
    return {"files": report, "tables": out}


def bronze_path(bronze_root: Path, table: str, snapshot_date: date) -> Path:
    return Path(bronze_root) / table / f"{snapshot_date.isoformat()}.parquet"
