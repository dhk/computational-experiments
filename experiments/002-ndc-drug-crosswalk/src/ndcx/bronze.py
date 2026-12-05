"""Bronze: every source file and field, as delivered, with lineage.

Each source becomes ``<bronze_root>/<table>/<snapshot_date>/data.parquet``, with
one text column per canonical column (``sources.py``) and these lineage columns:

    snapshot_date, _source_family, _source_member, _source_sha256,
    _line_number, _source_field_count, _extra_fields

Nothing is corrected or dropped. Delivered columns that map to no canonical
name, and values beyond the header's width, go into ``_extra_fields`` as a JSON
object keyed by the delivered header (or ``_pos_<n>``). A partition is written
only for sources present in the snapshot; the report says which were absent,
and silver merges a history only when its source was present, so a quarterly
CMS file missing from a weekly snapshot never closes its history.

Header rows are found, not assumed: CMS's ASP files carry title lines above
the header, so the header is the first of the first 50 rows that contains one
of the source's anchor columns. Lines before it are counted as preamble.
"""

from __future__ import annotations

import csv
import io
import json
import re
import sys
import zipfile
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from .sources import SOURCES, Source, find_files

BATCH_ROWS = 100_000
HEADER_SCAN = 50
LINEAGE = ("snapshot_date", "_source_family", "_source_member", "_source_sha256",
           "_line_number", "_source_field_count", "_extra_fields")
csv.field_size_limit(sys.maxsize)


def bronze_schema(source: Source) -> pa.Schema:
    fields = [pa.field(c, pa.string()) for c in source.columns]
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


def _decoded_lines(fh, stats: dict):
    for raw in fh:
        try:
            yield raw.decode("utf-8")
        except UnicodeDecodeError:
            stats["latin1_lines"] += 1
            yield raw.decode("latin-1")


def _reader(lines, source: Source):
    if source.quoted:
        return csv.reader(lines, delimiter=source.delimiter)
    return csv.reader(lines, delimiter=source.delimiter, quoting=csv.QUOTE_NONE)


def _find_header(reader, source: Source, stats: dict):
    for _ in range(HEADER_SCAN):
        try:
            row = next(reader)
        except StopIteration:
            return None
        canon = [source.canonical(c) for c in row]
        if any(a in canon for a in source.anchors):
            return row
        stats["preamble_lines"] += 1
    return None


def _member_streams(path: Path, source: Source):
    """Yield (member name, binary file object) for a source in a plain file or a zip."""
    if source.member is None:
        with open(path, "rb") as fh:
            yield path.name, fh
        return
    with zipfile.ZipFile(path) as zf:
        names = [n for n in zf.namelist() if re.fullmatch(source.member, n)]
        for n in names:
            with zf.open(n) as fh:
                yield f"{path.name}:{n}", fh


@contextmanager
def _writer(out_path: Path, schema: pa.Schema):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cols: dict[str, list] = {n: [] for n in schema.names}
    w = pq.ParquetWriter(out_path, schema, compression="zstd")

    def flush():
        if cols["_line_number"]:
            w.write_table(pa.table(cols, schema=schema))
            for v in cols.values():
                v.clear()

    try:
        yield cols, flush
        flush()
    finally:
        w.close()


def parse_member(fh, member: str, source: Source, sha: str | None, snapshot_date: date,
                 cols: dict, flush, stats: dict) -> None:
    reader = _reader(_decoded_lines(fh, stats), source)
    if source.header:
        header = _find_header(reader, source, stats)
        if header is None:
            stats["header_not_found"].append(member)
            return
        mapping = [source.canonical(h) for h in header]
        seen = set()
        for i, m in enumerate(mapping):  # a second column mapping to one name goes to extras
            if m in seen:
                mapping[i] = None
            seen.add(m)
        stats["headers"][member] = header
        stats.setdefault("missing_columns", {})[member] = sorted(set(source.columns) - seen)
        stats.setdefault("unexpected_columns", {})[member] = sorted(
            {h for h, m in zip(header, mapping) if m is None})
    else:
        header = list(source.columns)
        mapping = list(source.columns)
    width = len(header)
    for row in reader:
        if not row or (len(row) == 1 and not row[0].strip()):
            continue
        if source.trailing_delimiter and row and row[-1] == "":
            row = row[:-1]
        count = len(row)
        rec = dict.fromkeys(source.columns)
        extras = {}
        for i, v in enumerate(row):
            if i < width:
                if mapping[i] is not None:
                    rec[mapping[i]] = v
                elif v != "":
                    extras[header[i]] = v
            elif v != "":
                extras[f"_pos_{i + 1}"] = v
        stats["short_rows"] += count < width
        stats["long_rows"] += count > width
        for c in source.columns:
            cols[c].append(rec[c])
        cols["snapshot_date"].append(snapshot_date)
        cols["_source_family"].append(source.family)
        cols["_source_member"].append(member)
        cols["_source_sha256"].append(sha)
        cols["_line_number"].append(reader.line_num)
        cols["_source_field_count"].append(count)
        cols["_extra_fields"].append(json.dumps(extras, ensure_ascii=False) if extras else None)
        stats["rows"] += 1
        if len(cols["_line_number"]) >= BATCH_ROWS:
            flush()


def build_source(snap_dir: Path, bronze_root: Path, source: Source, snapshot_date: date,
                 manifest: dict | None = None) -> dict:
    paths = find_files(snap_dir, source.pattern)
    if not paths:
        return {"present": False}
    if len(paths) > 1 and not source.multi:
        raise ValueError(f"{source.table}: several files match {source.pattern!r}: {[p.name for p in paths]}")
    stats = {"present": True, "files": [p.name for p in paths], "rows": 0, "short_rows": 0, "long_rows": 0,
             "latin1_lines": 0, "preamble_lines": 0, "header_not_found": [], "headers": {},
             "members": []}
    out = Path(bronze_root) / source.table / snapshot_date.isoformat() / "data.parquet"
    files = (manifest or {}).get("files", {})
    with _writer(out, bronze_schema(source)) as (cols, flush):
        for p in paths:
            sha = (files.get(p.name) or {}).get("sha256")
            for member, fh in _member_streams(p, source):
                stats["members"].append(member)
                parse_member(fh, member, source, sha, snapshot_date, cols, flush, stats)
    if not stats["members"]:
        stats["member_not_found"] = True
    return stats


def build_bronze(snap_dir: Path, bronze_root: Path, snapshot_date: date, manifest: dict | None = None) -> dict:
    return {s.table: build_source(snap_dir, bronze_root, s, snapshot_date, manifest) for s in SOURCES}


def read_text_table(text: str, source: Source):  # used by tests
    stats = {"rows": 0, "short_rows": 0, "long_rows": 0, "latin1_lines": 0, "preamble_lines": 0,
             "header_not_found": [], "headers": {}}
    schema = bronze_schema(source)
    cols = {n: [] for n in schema.names}
    parse_member(io.BytesIO(text.encode()), "test", source, None, date(2026, 1, 1), cols, lambda: None, stats)
    return pa.table(cols, schema=schema), stats
