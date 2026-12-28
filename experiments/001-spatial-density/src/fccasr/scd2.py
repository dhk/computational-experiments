"""Slowly changing dimension, Type 2, over weekly snapshots.

A history table holds one row per version of a key's tracked attributes:

    <name>_sk, <key...>, <tracked...>, <carried...>, attr_hash,
    valid_from, valid_to, is_current, history_source

* ``valid_from`` is inclusive and ``valid_to`` exclusive; ``valid_to`` is null
  while the version is current. Both are *observation* dates (the snapshot in
  which we saw the change), not the FCC's business dates, which travel as
  carried attributes.
* Tracked attributes open a new version when they change. Carried attributes
  are copied from the snapshot row that opened the version and never trigger
  one (for example ``date_action``, which moves with every filing).
* A key missing from a snapshot has its current version closed. If it comes
  back, a new version opens.
* Merges are append-only: a snapshot older than the last merged one is
  refused, and re-merging the last one is a no-op, so reruns are safe.
* Several histories can be merged as one unit: :func:`merge_file` stages
  each new file and :func:`commit` swaps them in only after all were written.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from . import memtrace

META_KEY = b"fccasr.merged_snapshots"
OBSERVED = "observed"


@dataclass(frozen=True)
class SCD2Spec:
    name: str
    key: tuple[str, ...]
    tracked: tuple[str, ...]
    carried: tuple[str, ...] = field(default_factory=tuple)
    # Key columns that may be null; the rest must be present for a row to count.
    nullable_key: tuple[str, ...] = field(default_factory=tuple)

    @property
    def sk(self) -> str:
        return f"{self.name}_sk"

    def attr_cols(self) -> tuple[str, ...]:
        return self.tracked + self.carried


def merged_snapshots(history: pa.Table | None) -> list[str]:
    if history is None or not history.schema.metadata or META_KEY not in history.schema.metadata:
        return []
    return json.loads(history.schema.metadata[META_KEY])


def merged_snapshots_of(path) -> list[str]:
    """The snapshot dates merged into the history file at ``path``, oldest first; [] if it is missing."""
    path = Path(path)
    if not path.exists():
        return []
    meta = pq.read_schema(path).metadata or {}
    return sorted(json.loads(meta.get(META_KEY, b"[]")))


def _with_meta(table: pa.Table, snapshots: list[str]) -> pa.Table:
    meta = dict(table.schema.metadata or {})
    meta[META_KEY] = json.dumps(sorted(snapshots)).encode()
    return table.replace_schema_metadata(meta)


def _hash_expr(cols) -> str:
    parts = ", ".join(f"coalesce(cast({c} as varchar), chr(0))" for c in cols)
    return f"md5(concat_ws(chr(31), {parts}))"


def empty_history(spec: SCD2Spec, snapshot: pa.Table) -> pa.Table:
    fields = [pa.field(spec.sk, pa.string())]
    for c in spec.key + spec.attr_cols():
        f = snapshot.schema.field(c)
        fields.append(f.with_type(pa.string()) if pa.types.is_null(f.type) else f)
    fields += [pa.field("attr_hash", pa.string()), pa.field("valid_from", pa.date32()),
               pa.field("valid_to", pa.date32()), pa.field("is_current", pa.bool_()),
               pa.field("history_source", pa.string())]
    return pa.schema(fields).empty_table()


def merge(spec: SCD2Spec, history: pa.Table | None, snapshot: pa.Table, as_of: date) -> pa.Table:
    """Merge one snapshot (one row per key) into ``history``; returns the new history."""
    done = merged_snapshots(history)
    iso = as_of.isoformat()
    if done and iso < max(done):
        raise ValueError(f"{spec.name}: snapshot {iso} is older than last merged {max(done)}")
    if done and iso == max(done):
        return history
    if history is None:
        history = empty_history(spec, snapshot)

    con = duckdb.connect()
    memtrace.apply_limit(con)
    con.register("h", history)
    con.register("s", snapshot.select(list(spec.key + spec.attr_cols())).cast(pa.schema(
        [history.schema.field(c) for c in spec.key + spec.attr_cols()])))
    key = ", ".join(spec.key)
    dupes = con.sql(f"select count(*) from (select {key} from s group by all having count(*) > 1)").fetchall()[0][0]
    if dupes:
        raise ValueError(f"{spec.name}: snapshot {iso} has {dupes} duplicate keys")

    result = con.sql(_merge_sql(spec, iso, "h", "s")).to_arrow_table()
    result = result.select(history.schema.names).cast(history.schema.remove_metadata())
    return _with_meta(result, done + [iso])


def _merge_sql(spec: SCD2Spec, iso: str, h: str, s: str) -> str:
    """The new history: history ``h`` with snapshot ``s`` (one row per key) merged in as of ``iso``."""
    key = ", ".join(spec.key)
    cols = ", ".join(spec.key + spec.attr_cols())
    on = " and ".join(f"c.{k} is not distinct from n.{k}" for k in spec.key)
    sk_expr = f"md5(concat_ws(chr(31), '{spec.name}', {', '.join(f'cast({k} as varchar)' for k in spec.key)}, cast(valid_from as varchar)))"
    return f"""
        with n as (select {cols}, {_hash_expr(spec.tracked)} as attr_hash from {s}),
        cur as (select * from {h} where is_current),
        kept as (
            select c.* from cur c join n on {on} and c.attr_hash = n.attr_hash
        ),
        closed as (
            select c.* replace (date '{iso}' as valid_to, false as is_current)
            from cur c
            where not exists (select 1 from n where {on} and c.attr_hash = n.attr_hash)
        ),
        opened as (
            select {cols}, n.attr_hash, date '{iso}' as valid_from, cast(null as date) as valid_to,
                   true as is_current, '{OBSERVED}' as history_source
            from n
            where not exists (select 1 from cur c where {on} and c.attr_hash = n.attr_hash)
        ),
        opened_sk as (select {sk_expr} as {spec.sk}, * from opened)
        select * from {h} where not is_current
        union all by name select * from kept
        union all by name select * from closed
        union all by name select * from opened_sk
        order by {key}, valid_from
    """


def _sql_str(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def merge_file(con: duckdb.DuckDBPyConnection, spec: SCD2Spec, snapshot: str, path, as_of: date,
               staged: list[tuple[Path, Path]] | None = None) -> int:
    """:func:`merge` for histories too big to hold in memory; returns the history's row count.

    ``snapshot`` names a view or table on ``con``. The history is read from and
    written back to the Parquet file at ``path`` by DuckDB. Rows, columns, types
    and the merged-snapshots metadata are the same as :func:`merge` gives; the
    rows are not sorted, because sorting the whole history every week is what
    made one statement too big. Readers that need an order sort for themselves.

    The merge runs as three statements so that no single one holds much at once
    (one statement doing all of it needed over 7.4 GiB for the ULS frequency
    history in December 2026):

    1. the snapshot, cast to the history's types and hashed, into a temp table;
    2. the week's changes against the current versions: the surrogate keys of the
       versions that close and the versions that open, both small temp tables;
    3. the new history: the old file with the closed versions ended, plus the
       opened ones, with no sort of the whole history.

    With ``staged`` (a list), the new file is left beside ``path`` as ``.tmp`` and
    ``(tmp, path)`` is appended for :func:`commit`, so several histories can be
    swapped in together once all have been written; without it, ``path`` is
    replaced at once.
    """
    path = Path(path)
    if path.exists():
        missing = [k for k in spec.key if k not in pq.read_schema(path).names]
        if missing:
            raise ValueError(f"{spec.name}: history at {path} predates key column(s) {', '.join(missing)}; "
                             "delete it and rebuild silver from the earliest snapshot")
    done = json.loads(pq.read_schema(path).metadata.get(META_KEY, b"[]")) if path.exists() else []
    iso = as_of.isoformat()
    if done and iso < max(done):
        raise ValueError(f"{spec.name}: snapshot {iso} is older than last merged {max(done)}")
    if done and iso == max(done):
        return con.sql(f"select count(*) from read_parquet({_sql_str(str(path))})").fetchone()[0]

    attrs = spec.key + spec.attr_cols()
    rel = con.sql(f"select * from {snapshot} limit 0")
    snap_types = dict(zip(rel.columns, (str(t) for t in rel.types)))
    if path.exists():
        con.sql(f"create or replace temp view _h as select * from read_parquet({_sql_str(str(path))})")
    else:  # empty_history: the snapshot's types, with untyped nulls as text
        typed = lambda c: "varchar" if snap_types[c] == "NULL" else snap_types[c]
        con.sql("create or replace temp view _h as select "
                + ", ".join([f"null::varchar as {spec.sk}"] + [f"null::{typed(c)} as {c}" for c in attrs]
                            + ["null::varchar as attr_hash", "null::date as valid_from", "null::date as valid_to",
                               "null::boolean as is_current", "null::varchar as history_source"])
                + " where false")
    rel = con.sql("select * from _h")
    h_types = dict(zip(rel.columns, (str(t) for t in rel.types)))
    key = ", ".join(spec.key)
    on = " and ".join(f"c.{k} is not distinct from n.{k}" for k in spec.key)
    tmp = path.with_suffix(".parquet.tmp")
    try:
        # 1. The snapshot, once: cast, hashed, and checked for duplicate keys.
        with memtrace.step("snapshot", con):
            con.sql(f"create or replace temp table _n as select *, {_hash_expr(spec.tracked)} as attr_hash "
                    "from (select " + ", ".join(f"cast({c} as {h_types[c]}) as {c}" for c in attrs)
                    + f" from {snapshot})")
        dupes = con.sql(f"select count(*) from (select {key} from _n group by all having count(*) > 1)").fetchone()[0]
        if dupes:
            raise ValueError(f"{spec.name}: snapshot {iso} has {dupes} duplicate keys")

        # 2. The week's changes. A current version whose key and tracked attributes are
        # in the snapshot stays open; every other current version closes, and every
        # snapshot row without such a match opens a version.
        with memtrace.step("changes", con):
            con.sql(f"""create or replace temp table _closed as
                select c.{spec.sk} from _h c
                where c.is_current and not exists (select 1 from _n n where {on} and c.attr_hash = n.attr_hash)""")
            sk_expr = (f"md5(concat_ws(chr(31), '{spec.name}', "
                       f"{', '.join(f'cast({k} as varchar)' for k in spec.key)}, cast(date '{iso}' as varchar)))")
            con.sql(f"""create or replace temp table _opened as
                select {sk_expr} as {spec.sk}, n.*, date '{iso}' as valid_from, cast(null as date) as valid_to,
                       true as is_current, '{OBSERVED}' as history_source
                from _n n
                where not exists (select 1 from _h c where c.is_current and {on} and c.attr_hash = n.attr_hash)""")
        con.sql("drop table _n")

        # 3. The new history: the old rows with the closed ones ended, and the new versions.
        select = ", ".join(f"cast({c} as {t}) as {c}" for c, t in h_types.items())
        new_history = f"""
            select h.* replace (
                       case when x.{spec.sk} is not null and h.is_current then date '{iso}' else h.valid_to end
                           as valid_to,
                       case when x.{spec.sk} is not null and h.is_current then false else h.is_current end
                           as is_current)
            from _h h left join _closed x on x.{spec.sk} = h.{spec.sk}
            union all by name
            select * from _opened"""
        meta = json.dumps(sorted(done + [iso]))
        path.parent.mkdir(parents=True, exist_ok=True)
        with memtrace.step("write", con):
            con.sql(f"copy (select {select} from ({new_history})) to {_sql_str(str(tmp))} (format parquet, "
                    f"compression zstd, kv_metadata {{{_sql_str(META_KEY.decode())}: {_sql_str(meta)}}})")
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    finally:
        for t in ("_n", "_closed", "_opened"):
            con.sql(f"drop table if exists {t}")
    rows = con.sql(f"select count(*) from read_parquet({_sql_str(str(tmp))})").fetchone()[0]
    if staged is None:
        tmp.replace(path)
    else:
        staged.append((tmp, path))
    return rows


def commit(staged: list[tuple[Path, Path]]) -> None:
    """Swap in the histories that :func:`merge_file` staged, after all were written.

    Before each swap the current file gets a second name, ``.prev`` (a hard link,
    or a copy where links don't work), and the staged file then replaces it in
    one rename, so a history file is never missing, even if the process is killed.
    If any swap raises, the ones already made are undone from ``.prev`` and the
    staged files removed, so every history is left as it was. The ``.prev`` files
    are deleted once all swaps succeed. A kill in the middle can still leave some
    histories swapped; rerunning the build finishes the rest, because a history
    that already has the snapshot skips it.
    """
    moved: list[tuple[Path, Path | None]] = []  # (path, its .prev, or None if it had no file)
    try:
        for tmp, path in staged:
            prev = None
            if path.exists():
                prev = path.with_suffix(".parquet.prev")
                prev.unlink(missing_ok=True)  # left by an earlier run that was killed
                try:
                    os.link(path, prev)
                except OSError:
                    shutil.copy2(path, prev)
            moved.append((path, prev))
            tmp.replace(path)
    except BaseException:
        for path, prev in reversed(moved):
            if prev is not None and path.exists() and path.samefile(prev):
                prev.unlink()  # not swapped yet: path is still the old file (rename of a link to itself does nothing)
            elif prev is not None:
                prev.replace(path)
            else:
                path.unlink(missing_ok=True)
        discard(staged)
        raise
    for _, prev in moved:
        if prev is not None:
            prev.unlink(missing_ok=True)
    staged.clear()


def discard(staged: list[tuple[Path, Path]]) -> None:
    """Remove staged files after a failure, leaving every history as it was."""
    for tmp, _ in staged:
        tmp.unlink(missing_ok=True)
    staged.clear()


def seed_from_events(spec: SCD2Spec, history: pa.Table, events: pa.Table,
                     source: str, order_col: str | None = None) -> pa.Table:
    """Prepend versions reconstructed from dated events, before each key's first observation.

    ``events`` has the key, the attribute columns and ``event_date``. Events on or
    after a key's first observed ``valid_from`` are ignored. Consecutive events
    with the same tracked attributes collapse into one version. The last seeded
    version ends where observation starts: the key's first observed
    ``valid_from``, or the first merged snapshot for keys never observed.
    Re-running replaces earlier rows from the same ``source``.
    """
    done = merged_snapshots(history)
    if not done:
        raise ValueError("seed after at least one observed snapshot has been merged")
    first_snapshot = min(done)
    con = duckdb.connect()
    memtrace.apply_limit(con)
    con.register("h", history)
    con.register("e", events)
    key = ", ".join(spec.key)
    cols = ", ".join(spec.key + spec.attr_cols())
    order = f", {order_col}" if order_col else ""
    sk_expr = f"md5(concat_ws(chr(31), '{spec.name}', {', '.join(f'cast({k} as varchar)' for k in spec.key)}, cast(valid_from as varchar)))"
    result = con.sql(f"""
        with base as (select * from h where history_source <> '{source}'),
        first_obs as (
            select {key}, min(valid_from) as first_from from base
            where history_source = '{OBSERVED}' group by all
        ),
        ev as (
            select e.*, {_hash_expr(spec.tracked)} as attr_hash,
                   coalesce(f.first_from, date '{first_snapshot}') as boundary
            from e left join first_obs f using ({key})
            where e.event_date is not null
              and e.event_date < coalesce(f.first_from, date '{first_snapshot}')
        ),
        last_per_day as (
            select * from ev
            qualify row_number() over (partition by {key}, event_date order by event_date{order} desc) = 1
        ),
        changes as (
            select *, lag(attr_hash) over (partition by {key} order by event_date) as prev_hash
            from last_per_day
        ),
        versions as (
            select {cols}, attr_hash, event_date as valid_from,
                   coalesce(lead(event_date) over (partition by {key} order by event_date), boundary) as valid_to,
                   false as is_current, '{source}' as history_source
            from changes where prev_hash is null or prev_hash <> attr_hash
        )
        select * from base
        union all by name select {sk_expr} as {spec.sk}, * from versions
        order by {key}, valid_from
    """).to_arrow_table()
    result = result.select(history.schema.names).cast(history.schema.remove_metadata())
    return _with_meta(result, done)


def as_of(history: pa.Table, on: date) -> pa.Table:
    """Versions in effect on a date."""
    con = duckdb.connect()
    memtrace.apply_limit(con)
    con.register("h", history)
    return con.sql(
        "select * from h where valid_from <= $on and (valid_to is null or $on < valid_to)",
        params={"on": on},
    ).to_arrow_table()
