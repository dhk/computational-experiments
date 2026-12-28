"""Slowly changing dimension, Type 2, over weekly snapshots.

A history table holds one row per version of a key's tracked attributes:

    <name>_sk, <key...>, <tracked...>, <carried...>, attr_hash,
    valid_from, valid_to, is_current, history_source

* ``valid_from`` is inclusive and ``valid_to`` exclusive; ``valid_to`` is null
  while the version is current. Both are *observation* dates (the snapshot in
  which we saw the change), not the source's business dates, which travel as
  carried attributes.
* Tracked attributes open a new version when they change. Carried attributes
  are copied from the snapshot row that opened the version and never trigger
  one (for example a listing certification date, which moves with every relisting).
* A key missing from a snapshot has its current version closed. If it comes
  back, a new version opens.
* Folded attributes (``fold``, a subset of ``tracked``) are compared with case and runs of
  whitespace ignored, so ``Celltrion, Inc.`` and ``CELLTRION,  INC.`` are one version. The
  version keeps the spelling that opened it.
* Merges are append-only: a snapshot older than the last merged one is
  refused, and re-merging the last one is a no-op, so reruns are safe.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date

import duckdb
import pyarrow as pa

META_KEY = b"ndcx.merged_snapshots"
OBSERVED = "observed"


@dataclass(frozen=True)
class SCD2Spec:
    name: str
    key: tuple[str, ...]
    tracked: tuple[str, ...]
    carried: tuple[str, ...] = field(default_factory=tuple)
    fold: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self):
        if not set(self.fold) <= set(self.tracked):
            raise ValueError(f"{self.name}: fold columns must be tracked: {sorted(set(self.fold) - set(self.tracked))}")

    @property
    def sk(self) -> str:
        return f"{self.name}_sk"

    def attr_cols(self) -> tuple[str, ...]:
        return self.tracked + self.carried


def merged_snapshots(history: pa.Table | None) -> list[str]:
    if history is None or not history.schema.metadata or META_KEY not in history.schema.metadata:
        return []
    return json.loads(history.schema.metadata[META_KEY])


def _with_meta(table: pa.Table, snapshots: list[str]) -> pa.Table:
    meta = dict(table.schema.metadata or {})
    meta[META_KEY] = json.dumps(sorted(snapshots)).encode()
    return table.replace_schema_metadata(meta)


def fold_sql(expr: str) -> str:
    """SQL for a name with case and runs of whitespace ignored: the comparison key of a folded column."""
    return f"lower(regexp_replace(trim({expr}), '[[:space:]]+', ' ', 'g'))"


def _hash_expr(cols, fold=()) -> str:
    parts = ", ".join(
        f"coalesce({fold_sql(f'cast({c} as varchar)') if c in fold else f'cast({c} as varchar)'}, chr(0))"
        for c in cols)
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
    con.register("h", history)
    con.register("s", snapshot.select(list(spec.key + spec.attr_cols())).cast(pa.schema(
        [history.schema.field(c) for c in spec.key + spec.attr_cols()])))
    key = ", ".join(spec.key)
    dupes = con.sql(f"select count(*) from (select {key} from s group by all having count(*) > 1)").fetchall()[0][0]
    if dupes:
        raise ValueError(f"{spec.name}: snapshot {iso} has {dupes} duplicate keys")

    cols = ", ".join(spec.key + spec.attr_cols())
    on = " and ".join(f"c.{k} is not distinct from n.{k}" for k in spec.key)
    sk_expr = f"md5(concat_ws(chr(31), '{spec.name}', {', '.join(f'cast({k} as varchar)' for k in spec.key)}, cast(valid_from as varchar)))"
    con.sql(f"""
        create temp table n as
        select {cols}, {_hash_expr(spec.tracked, spec.fold)} as attr_hash from s
    """)
    # With folded columns the current versions are re-hashed the same way, so a history written
    # before a column was folded compares like one written after.
    cur = (f"select * replace ({_hash_expr(spec.tracked, spec.fold)} as attr_hash) from h where is_current"
           if spec.fold else "select * from h where is_current")
    result = con.sql(f"""
        with cur as ({cur}),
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
        select * from h where not is_current
        union all by name select * from kept
        union all by name select * from closed
        union all by name select * from opened_sk
        order by {key}, valid_from
    """).to_arrow_table()
    result = result.select(history.schema.names).cast(history.schema.remove_metadata())
    return _with_meta(result, done + [iso])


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
            select e.*, {_hash_expr(spec.tracked, spec.fold)} as attr_hash,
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
    con.register("h", history)
    return con.sql(
        "select * from h where valid_from <= $on and (valid_to is null or $on < valid_to)",
        params={"on": on},
    ).to_arrow_table()
