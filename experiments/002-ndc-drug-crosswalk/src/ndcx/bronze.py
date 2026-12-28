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

A partition counts as loaded only when its file parsed: every matching file
had a member the source names, every member had a recognised header, and at
least one row came out. The rows go to ``data.parquet.part`` and are moved to
``data.parquet`` only then, beside a ``_loaded.json`` that names the snapshot,
files, their SHA-256 from the manifest, members and rows (``LOADED``). A
present file that fails leaves no partition at all, and the report says why
(``failed``); the pipeline then stops the build, so silver never carries an
older partition forward in place of a file that arrived but could not be read.
No source is allowed zero rows (``Source.allow_empty`` is False for all).

Header rows are found, not assumed: CMS's ASP files carry title lines above
the header, so the header is the first of the first 50 rows that contains one
of the source's anchor columns. Lines before it are counted as preamble.

MED-RT is XML. Each record element (``Source.xml_record``) becomes a row: its
child elements' text fills the canonical columns, and any other child, or a
nested one such as a qualifier, goes to ``_extra_fields``. For XML rows
``_line_number`` is the record's position in the file, from 1, and
``_source_field_count`` its number of child elements. MeSH records are read by
an extractor (``Source.xml_rows``, ``mesh.py``) that makes one row per concept
or heading mapping from the fields it needs; those rows carry their record's
position and child count, and no extras: the full records stay in ``raw/``.
The ICD-10-CM tabular list is read the same way (``icd10cm.py``), one row per
three-character category under its chapter.

Some text files are neither delimited nor XML: the OBO flat files of the disease
ontologies and the fixed-width ICD-10-CM order file. For those an extractor
(``Source.line_rows``, ``ontology.py``) reads the decoded lines and makes rows;
``_line_number`` is the line the row came from, ``_source_field_count`` the
number of values the extractor found on it, and there are no extras.
The parser is the
standard library's expat, which fetches no external entities and, from expat
2.4, refuses entity-expansion attacks.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import multiprocessing
import os
import re
import sys
import time
import zipfile
from xml.etree.ElementTree import iterparse
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from .icd10cm import EXTRACTORS as ICD10CM_EXTRACTORS
from .mesh import EXTRACTORS as MESH_EXTRACTORS
from .ontology import LINE_EXTRACTORS, OPTIONAL_COLUMNS
from .sources import SOURCES, Source, find_files

BATCH_ROWS = 100_000
PROGRESS_ROWS = 1_000_000
LOG_FORMAT = "%(asctime)s %(message)s"
log = logging.getLogger("ndcx")
HEADER_SCAN = 50
LOADED = "_loaded.json"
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


EXTRACTORS = MESH_EXTRACTORS | ICD10CM_EXTRACTORS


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


class _Writer:
    """Buffers rows column by column and writes them to Parquet in batches.

    Lineage values that are the same for every row of a member (snapshot date,
    family, member, checksum) are held once in ``consts`` and expanded at flush.
    """

    CONST = ("snapshot_date", "_source_family", "_source_member", "_source_sha256")

    def __init__(self, out_path: Path | None, schema: pa.Schema):
        self.schema = schema
        self.cols: dict[str, list] = {n: [] for n in schema.names if n not in self.CONST}
        self.consts: dict = dict.fromkeys(self.CONST)
        self.tables: list[pa.Table] = []
        self.w = None
        if out_path is not None:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            self.w = pq.ParquetWriter(out_path, schema, compression="zstd")

    def set_member(self, **consts) -> None:
        self.flush()
        self.consts.update(consts)

    def flush(self) -> None:
        n = len(self.cols["_line_number"])
        if not n:
            return
        arrays = []
        for f in self.schema:
            if f.name in self.CONST:
                arrays.append(pa.array([self.consts[f.name]] * n, f.type))
            else:
                arrays.append(pa.array(self.cols[f.name], f.type))
        t = pa.Table.from_arrays(arrays, schema=self.schema)
        if self.w is not None:
            self.w.write_table(t)
        else:
            self.tables.append(t)
        for v in self.cols.values():
            v.clear()

    def close(self) -> None:
        self.flush()
        if self.w is not None:
            self.w.close()

    def table(self) -> pa.Table:
        return pa.concat_tables(self.tables) if self.tables else self.schema.empty_table()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _subtree(el) -> dict:
    """An element's children as JSON-ready data, losing nothing: a leaf is its text, a nested
    child is its own dict, and a tag that repeats becomes a list in document order."""
    out: dict = {}
    text = (el.text or "").strip()
    if text:
        out["_text"] = text
    for child in el:
        tag = _local(child.tag)
        value = _subtree(child) if len(child) else (child.text or "")
        if tag not in out:
            out[tag] = value
        elif isinstance(out[tag], list):  # a single value is a str or dict, never a list
            out[tag].append(value)
        else:
            out[tag] = [out[tag], value]
    return out


def parse_xml_member(fh, member: str, source: Source, writer: _Writer, stats: dict) -> None:
    """One row per ``source.xml_record`` element, streamed so the whole tree is never held."""
    cols = writer.cols
    seen: set[str] = set()
    unexpected: set[str] = set()
    rows = depth = records = 0
    root = None
    extract = EXTRACTORS[source.xml_rows] if source.xml_rows else None
    for event, el in iterparse(fh, events=("start", "end")):
        if event == "start":
            if root is None:
                root = el
            depth += 1
            continue
        depth -= 1
        if extract is not None and _local(el.tag) == source.xml_record:
            records += 1  # MeSH: the extractor's rows, each carrying the record's position
            for values in extract(el):
                seen.update(k for k, v in values.items() if v is not None)
                for c in source.columns:
                    cols[c].append(values.get(c))
                cols["_line_number"].append(records)
                cols["_source_field_count"].append(len(el))
                cols["_extra_fields"].append(None)
                rows += 1
                if rows % BATCH_ROWS == 0:
                    writer.flush()
            el.clear()
        elif _local(el.tag) == source.xml_record:
            values: dict[str, str] = {}
            extras: dict[str, list] = {}
            children = list(el)
            for child in children:
                tag = _local(child.tag)
                if len(child):  # nested, for example <qualifier><name/><value/></qualifier>
                    extras.setdefault(tag, []).append(_subtree(child))
                    unexpected.add(tag)
                elif tag in source.columns and tag not in values:
                    values[tag] = child.text or ""
                else:
                    extras.setdefault(tag, []).append(child.text or "")
                    unexpected.add(tag)
            seen.update(values)
            for c in source.columns:
                cols[c].append(values.get(c))
            rows += 1
            cols["_line_number"].append(rows)
            cols["_source_field_count"].append(len(children))
            cols["_extra_fields"].append(json.dumps(extras, ensure_ascii=False) if extras else None)
            el.clear()
            if rows % BATCH_ROWS == 0:
                writer.flush()
        if depth == 1 and root is not None:
            root.clear()  # drop finished top-level elements (concepts, terminology headers)
    stats["rows"] += rows
    stats.setdefault("missing_columns", {})[member] = sorted(set(source.columns) - seen)
    stats.setdefault("unexpected_columns", {})[member] = sorted(unexpected)


def parse_line_member(fh, member: str, source: Source, writer: _Writer, stats: dict) -> None:
    """Rows from a line extractor (OBO tags, a fixed-width file); each row keeps its line number."""
    cols = writer.cols
    seen: set[str] = set()
    rows = 0
    for line_no, values in LINE_EXTRACTORS[source.line_rows](_decoded_lines(fh, stats)):
        found = [k for k, v in values.items() if v is not None]
        seen.update(found)
        for c in source.columns:
            cols[c].append(values.get(c))
        cols["_line_number"].append(line_no)
        cols["_source_field_count"].append(len(found))
        cols["_extra_fields"].append(None)
        rows += 1
        if rows % BATCH_ROWS == 0:
            writer.flush()
            if rows % PROGRESS_ROWS == 0:
                log.info("bronze %s: %s rows", source.table, f"{stats['rows'] + rows:,}")
    stats["rows"] += rows
    optional = OPTIONAL_COLUMNS.get(source.line_rows, ())
    stats.setdefault("missing_columns", {})[member] = sorted(set(source.columns) - seen - set(optional))
    stats.setdefault("unexpected_columns", {})[member] = []


def parse_member(fh, member: str, source: Source, sha: str | None, snapshot_date: date,
                 writer: _Writer, stats: dict) -> None:
    writer.set_member(snapshot_date=snapshot_date, _source_family=source.family, _source_member=member,
                      _source_sha256=sha)
    if source.xml_record:
        parse_xml_member(fh, member, source, writer, stats)
        return
    if source.line_rows:
        parse_line_member(fh, member, source, writer, stats)
        return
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
            {h for h, m in zip(header, mapping) if m is None and h.strip()})
    else:
        header = list(source.columns)
        mapping = list(source.columns)
    width = len(header)
    cols = writer.cols
    # Bound appends, worked out once per member: the row loop is the hot path.
    mapped = [(cols[m].append, i) for i, m in enumerate(mapping) if m is not None]
    absent = [cols[c].append for c in source.columns if c not in mapping]
    # A blank header cell (CMS pads rows with trailing commas) keys its extras by position.
    unmapped = [(i, header[i] if header[i].strip() else f"_pos_{i + 1}") for i, m in enumerate(mapping) if m is None]
    line_app, count_app, extra_app = (cols["_line_number"].append, cols["_source_field_count"].append,
                                      cols["_extra_fields"].append)
    trailing = source.trailing_delimiter
    rows = short = long_ = 0
    for row in reader:
        if not any(f.strip() for f in row):  # blank lines, and CMS's rows of bare commas
            continue
        if trailing and row[-1] == "":
            row = row[:-1]
        count = len(row)
        if count >= width:
            for app, i in mapped:
                app(row[i])
        else:
            short += 1
            for app, i in mapped:
                app(row[i] if i < count else None)
        for app in absent:
            app(None)
        extras = None
        for i, h in unmapped:
            if i < count and row[i] != "":
                if extras is None:
                    extras = {}
                extras[h] = row[i]
        if count > width:
            long_ += 1
            for i in range(width, count):
                if row[i] != "":
                    if extras is None:
                        extras = {}
                    extras[f"_pos_{i + 1}"] = row[i]
        line_app(reader.line_num)
        count_app(count)
        extra_app(json.dumps(extras, ensure_ascii=False) if extras else None)
        rows += 1
        if rows % BATCH_ROWS == 0:
            writer.flush()
            if rows % PROGRESS_ROWS == 0:
                log.info("bronze %s: %s rows", source.table, f"{stats['rows'] + rows:,}")
    stats["rows"] += rows
    stats["short_rows"] += short
    stats["long_rows"] += long_


def failure(source: Source, stats: dict) -> str | None:
    """Why a present source's partition is not a load, or None when it is."""
    if not stats["members"]:
        return f"no member matching {source.member!r} in {stats['files']}"
    if stats["header_not_found"]:
        return f"no header with {list(source.anchors)} in the first {HEADER_SCAN} rows of {stats['header_not_found']}"
    if stats["rows"] == 0 and not source.allow_empty:
        return "no rows"
    return None


def partition_loaded(part_dir: Path) -> dict | None:
    """The ``_loaded.json`` record of a bronze partition that loaded, or None (no record, or no file)."""
    part_dir = Path(part_dir)
    rec = part_dir / LOADED
    if not (rec.exists() and (part_dir / "data.parquet").exists()):
        return None
    body = json.loads(rec.read_text())
    return body if body.get("rows", 0) > 0 or body.get("allow_empty") else None


def build_source(snap_dir: Path, bronze_root: Path, source: Source, snapshot_date: date,
                 manifest: dict | None = None) -> dict:
    paths = find_files(snap_dir, source.pattern)
    part_dir = Path(bronze_root) / source.table / snapshot_date.isoformat()
    out = part_dir / "data.parquet"
    tmp = part_dir / "data.parquet.part"
    for stale in (out, tmp, part_dir / LOADED):  # an earlier build of this snapshot is replaced, never kept
        stale.unlink(missing_ok=True)
    if not paths:
        return {"present": False}
    if len(paths) > 1 and not source.multi:
        raise ValueError(f"{source.table}: several files match {source.pattern!r}: {[p.name for p in paths]}")
    t0 = time.monotonic()
    log.info("bronze %s: reading %s", source.table, ", ".join(p.name for p in paths))
    stats = {"present": True, "files": [p.name for p in paths], "rows": 0, "short_rows": 0, "long_rows": 0,
             "latin1_lines": 0, "preamble_lines": 0, "header_not_found": [], "headers": {},
             "members": []}
    files = (manifest or {}).get("files", {})
    shas = {p.name: (files.get(p.name) or {}).get("sha256") for p in paths}
    writer = _Writer(tmp, bronze_schema(source))
    try:
        for p in paths:
            for member, fh in _member_streams(p, source):
                stats["members"].append(member)
                parse_member(fh, member, source, shas[p.name], snapshot_date, writer, stats)
    finally:
        writer.close()
    if not stats["members"]:
        stats["member_not_found"] = True
    stats["seconds"] = round(time.monotonic() - t0, 1)
    why = failure(source, stats)
    if why:
        tmp.unlink(missing_ok=True)
        stats["failed"] = why
        log.warning("bronze %s: not loaded: %s", source.table, why)
        return stats
    tmp.replace(out)
    (part_dir / LOADED).write_text(json.dumps({
        "table": source.table, "family": source.family, "snapshot_date": snapshot_date.isoformat(),
        "files": shas, "members": stats["members"], "rows": stats["rows"], "allow_empty": source.allow_empty,
    }, indent=2) + "\n")
    stats["loaded"] = True
    log.info("bronze %s: %s rows in %.0fs", source.table, f"{stats['rows']:,}", stats["seconds"])
    return stats


def _init_worker(level: int) -> None:
    if not logging.getLogger().handlers:
        logging.basicConfig(level=level, format=LOG_FORMAT, stream=sys.stderr)


def _size(snap_dir: Path, source: Source) -> int:
    return sum(p.stat().st_size for p in find_files(snap_dir, source.pattern))


def build_bronze(snap_dir: Path, bronze_root: Path, snapshot_date: date, manifest: dict | None = None,
                 workers: int | None = None) -> dict:
    """Build every source's bronze partition, several sources at once.

    ``workers`` defaults to the CPU count (at most one per present source);
    1 runs them one after another in this process.
    """
    sources = sorted((s for s in SOURCES if find_files(snap_dir, s.pattern)),
                     key=lambda s: -_size(snap_dir, s))  # largest first, so it isn't left till last
    results = {s.table: {"present": False} for s in SOURCES}
    workers = min(workers or os.cpu_count() or 1, len(sources)) or 1
    if workers == 1:
        for s in sources:
            results[s.table] = build_source(snap_dir, bronze_root, s, snapshot_date, manifest)
        return results
    # spawn, not fork: DuckDB and Arrow run threads, and forking a threaded process can deadlock.
    with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn"), initializer=_init_worker,
                             initargs=(logging.getLogger("ndcx").getEffectiveLevel(),)) as ex:
        futures = {s.table: ex.submit(build_source, snap_dir, bronze_root, s, snapshot_date, manifest)
                   for s in sources}
        for table, f in futures.items():
            results[table] = f.result()
    return results


def read_text_table(text: str, source: Source):  # used by tests
    stats = {"rows": 0, "short_rows": 0, "long_rows": 0, "latin1_lines": 0, "preamble_lines": 0,
             "header_not_found": [], "headers": {}}
    writer = _Writer(None, bronze_schema(source))
    parse_member(io.BytesIO(text.encode()), "test", source, None, date(2026, 1, 1), writer, stats)
    writer.close()
    return writer.table(), stats
