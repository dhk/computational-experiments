"""Bronze: every FCC record type and field, as delivered, with lineage.

Each ``xx.dat`` member becomes ``<bronze_root>/<family>_<xx>/<snapshot_date>/data.parquet``.
All source fields are kept as text. Nothing is corrected here, so silver can
always be rebuilt from bronze.

Two defensive choices, because the files could not be inspected from the
environment this was written in:

* A physical line that does not start with ``"<record type>|"`` is treated as a
  continuation of the previous record (a line break inside a remark), and is
  joined back with ``"\\n"``.
* Fields beyond the published layout are kept, pipe-joined, in
  ``_extra_fields``; records with fewer fields are padded with nulls.
  ``_source_field_count`` records what was actually on the line.
"""

from __future__ import annotations

import csv
import zipfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from .schema import FAMILIES, LAYOUTS, table_name

BATCH_ROWS = 100_000
LINEAGE = ("snapshot_date", "_source_family", "_source_member", "_source_sha256",
           "_line_number", "_source_field_count", "_extra_fields")
SUPPRESSION_KEYS = ("unique_system_identifier", "registration_number", "faa_study_number")


def bronze_schema(record_type: str, layout=None) -> pa.Schema:
    fields = [pa.field(f.name, pa.string()) for f in (layout or LAYOUTS[record_type])]
    fields += [
        pa.field("snapshot_date", pa.date32(), nullable=False),
        pa.field("_source_family", pa.string(), nullable=False),
        pa.field("_source_member", pa.string(), nullable=False),
        pa.field("_source_sha256", pa.string()),
        pa.field("_line_number", pa.int64(), nullable=False),
        pa.field("_source_field_count", pa.int32(), nullable=False),
        pa.field("_extra_fields", pa.string()),
    ]
    return pa.schema(fields)


@dataclass
class Suppressions:
    """Identifiers removed from every layer on request (corrections and takedowns)."""
    values: dict[str, set[str]] = field(default_factory=lambda: {k: set() for k in SUPPRESSION_KEYS})

    @classmethod
    def load(cls, path: Path | None, keys=SUPPRESSION_KEYS) -> "Suppressions":
        s = cls({k: set() for k in keys})
        if path and Path(path).exists():
            with open(path, newline="") as fh:
                for row in csv.DictReader(fh):
                    key, value = row["key"].strip(), row["value"].strip()
                    if key not in s.values:
                        raise ValueError(f"unknown suppression key {key!r}; use one of {tuple(keys)}")
                    s.values[key].add(value)
        return s

    def hit(self, record: dict) -> bool:
        return any((record.get(k) or "").strip() in v for k, v in self.values.items() if v)


def _decode(raw: bytes, stats: dict) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        stats["latin1_lines"] += 1
        return raw.decode("latin-1")


def iter_records(lines, record_type: str, stats: dict):
    """Yield (first_line_number, text) per logical record from raw byte lines."""
    prefix = f"{record_type}|"
    current, start = None, 0
    for n, raw in enumerate(lines, start=1):
        text = _decode(raw, stats).rstrip("\r\n")
        if text.startswith(prefix):
            if current is not None:
                yield start, current
            current, start = text, n
        elif current is None:
            if text.strip():
                stats["orphan_lines"] += 1
        else:
            current += "\n" + text
            stats["continuation_lines"] += 1
    if current is not None:
        yield start, current


def split_record(text: str, n_fields: int) -> tuple[list[str | None], int, str | None]:
    parts = text.split("|")
    count = len(parts)
    extra = "|".join(parts[n_fields:]) if count > n_fields else None
    values = parts[:n_fields] + [None] * max(0, n_fields - count)
    return values, count, extra


def write_member(member_lines, family: str, record_type: str, snapshot_date: date,
                 source_sha256: str | None, out_path: Path, suppressions: Suppressions,
                 layout=None) -> dict:
    layout = layout or LAYOUTS[record_type]
    names = [f.name for f in layout]
    schema = bronze_schema(record_type, layout)
    stats = {"rows": 0, "suppressed": 0, "short_rows": 0, "long_rows": 0,
             "continuation_lines": 0, "orphan_lines": 0, "latin1_lines": 0}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    member_name = f"{record_type}.dat"
    cols: dict[str, list] = {n: [] for n in schema.names}
    with pq.ParquetWriter(out_path, schema, compression="zstd") as writer:
        def flush():
            if cols["_line_number"]:
                writer.write_table(pa.table(cols, schema=schema))
                for v in cols.values():
                    v.clear()

        for line_no, text in iter_records(member_lines, record_type, stats):
            values, count, extra = split_record(text, len(names))
            rec = dict(zip(names, values))
            if suppressions.hit(rec):
                stats["suppressed"] += 1
                continue
            stats["short_rows"] += count < len(names)
            stats["long_rows"] += count > len(names)
            for n in names:
                cols[n].append(rec[n])
            cols["snapshot_date"].append(snapshot_date)
            cols["_source_family"].append(family)
            cols["_source_member"].append(member_name)
            cols["_source_sha256"].append(source_sha256)
            cols["_line_number"].append(line_no)
            cols["_source_field_count"].append(count)
            cols["_extra_fields"].append(extra)
            stats["rows"] += 1
            if len(cols["_line_number"]) >= BATCH_ROWS:
                flush()
        flush()
    return stats


def build_bronze(snap_dir: Path, bronze_root: Path, snapshot_date: date,
                 manifest: dict | None = None, suppressions: Suppressions | None = None) -> dict:
    """Parse every family zip present in ``snap_dir``. Returns per-table stats."""
    suppressions = suppressions or Suppressions()
    report: dict[str, dict] = {}
    for family, spec in FAMILIES.items():
        zpath = Path(snap_dir) / spec["zip"]
        if not zpath.exists():
            continue
        sha = ((manifest or {}).get("files", {}).get(family) or {}).get("sha256")
        with zipfile.ZipFile(zpath) as zf:
            members = {Path(m).name.upper(): m for m in zf.namelist()}
            expected = {f"{rt}.DAT" for rt in spec["records"]}
            report[f"{family}:unrecognised_members"] = sorted(set(members) - expected)
            for rt in spec["records"]:
                tname = table_name(family, rt)
                out = Path(bronze_root) / tname / snapshot_date.isoformat() / "data.parquet"
                member = members.get(f"{rt}.DAT")
                if member is None:
                    report[tname] = {"missing": True}
                    # An empty partition keeps downstream SQL simple and is honest about absence.
                    write_member([], family, rt, snapshot_date, sha, out, suppressions)
                    continue
                with zf.open(member) as fh:
                    report[tname] = write_member(fh, family, rt, snapshot_date, sha, out, suppressions)
    return report
