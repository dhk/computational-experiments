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

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from . import memtrace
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


def _sql_str(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


# Whitespace that str.strip() removes, so suppressions match exactly as in write_member.
_WS = " || ".join(f"chr({c})" for c in (32, 9, 10, 11, 12, 13))


def write_member_duckdb(member_lines, family: str, record_type: str, snapshot_date: date,
                        source_sha256: str | None, out_path: Path, suppressions: Suppressions,
                        layout=None, key_aliases: dict[str, str] | None = None,
                        temp_dir: Path | None = None) -> dict:
    """Same rows, columns and stats as :func:`write_member`, several times faster on large members.

    Python still walks the lines, because decoding (UTF-8, else Latin-1, per
    line), continuation lines and line numbers are decided line by line. That
    loop only collects ``(line number, text)``; DuckDB then splits on ``|``,
    pads or trims to the layout, applies suppressions and counts short and
    long rows, which were the slow per-field Python work. ``key_aliases`` maps a
    suppression key to the column that holds it when the names differ (ULS PA
    spells ``call_sign`` as ``callsign``).
    """
    layout = layout or LAYOUTS[record_type]
    names = [f.name for f in layout]
    n = len(names)
    stats = {"rows": 0, "suppressed": 0, "short_rows": 0, "long_rows": 0,
             "continuation_lines": 0, "orphan_lines": 0, "latin1_lines": 0}
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    member_name = f"{record_type}.dat"
    con = duckdb.connect()
    memtrace.apply_limit(con)
    try:
        if temp_dir:
            con.execute(f"set temp_directory = {_sql_str(str(temp_dir))}")
        con.execute("create temp table raw (_line_number bigint, txt varchar)")
        lines, texts = [], []

        def stage():
            if lines:
                batch = pa.table({"_line_number": pa.array(lines, pa.int64()), "txt": pa.array(texts, pa.string())})
                con.register("batch", batch)
                con.execute("insert into raw select * from batch")
                con.unregister("batch")
                lines.clear()
                texts.clear()

        with memtrace.step("load", con, temp_dir):
            for line_no, text in iter_records(member_lines, record_type, stats):
                lines.append(line_no)
                texts.append(text)
                if len(lines) >= BATCH_ROWS:
                    stage()
            stage()

        aliases = key_aliases or {}
        hits = []
        for key, vals in suppressions.values.items():
            col = key if key in names else aliases.get(key)
            if vals and col in names:
                field = f"trim(coalesce(p[{names.index(col) + 1}], ''), {_WS})"
                hits.append(f"{field} in ({', '.join(map(_sql_str, sorted(vals)))})")
        hit = " or ".join(hits) or "false"
        with memtrace.step("split", con, temp_dir):
            con.execute(f"create temp table parts as select _line_number, string_split(txt, '|') as p, "
                        f"({hit}) as hit from raw")
            con.execute("drop table raw")
        rows, sup, short, long_ = con.execute(
            f"select count(*) filter (where not hit), count(*) filter (where hit), "
            f"count(*) filter (where not hit and len(p) < {n}), "
            f"count(*) filter (where not hit and len(p) > {n}) from parts").fetchone()
        stats.update(rows=int(rows), suppressed=int(sup), short_rows=int(short), long_rows=int(long_))
        cols = ", ".join(f'p[{k + 1}] as "{name}"' for k, name in enumerate(names))
        query = (f"select {cols}, date {_sql_str(snapshot_date.isoformat())} as snapshot_date, "
                 f"{_sql_str(family)} as _source_family, {_sql_str(member_name)} as _source_member, "
                 f"{_sql_str(source_sha256) if source_sha256 else 'null::varchar'} as _source_sha256, "
                 f"_line_number, len(p)::integer as _source_field_count, "
                 f"case when len(p) > {n} then array_to_string(p[{n + 1}:], '|') end as _extra_fields "
                 f"from parts where not hit order by _line_number")
        # DuckDB writes Parquet on all cores; pyarrow's single-threaded writer was
        # half the run time. Column names, order and types match bronze_schema;
        # DuckDB marks every column optional, which nothing downstream reads.
        with memtrace.step("write", con, temp_dir):
            con.execute(f"copy ({query}) to {_sql_str(str(out_path))} "
                        f"(format parquet, compression zstd, row_group_size {BATCH_ROWS})")
    finally:
        con.close()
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
