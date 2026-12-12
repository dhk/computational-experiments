"""Gold: the star schema, rebuilt in full from silver after each snapshot.

* ``dim_entity``: one row per entity version (SCD Type 2, observation time),
  keyed by ``entity_sk``; ``id_rssd`` is the durable key.
* ``dim_date``: calendar.
* ``fact_ownership``: one row per relationship version, in source valid time.
* ``fact_top_holder``: the top-tier controlling entity of each entity, by date range.
* ``fact_structure_event``: mergers, splits, sales and failures.
* ``fact_entity_change``: what changed between each pair of consecutive snapshots,
  for entities and for relationship rows (including the source's own revisions).

Files: ``gold/<table>.parquet``. Nothing here reads bronze.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from .schema import CODE_TABLES
from .silver import ENTITY_SPEC, HISTORY_FILE, silver_path

GOLD_TABLES = ("dim_entity", "dim_date", "fact_ownership", "fact_top_holder",
               "fact_structure_event", "fact_entity_change")
FOREVER = date.max  # internal stand-in for an open-ended range


def silver_snapshots(silver_root: Path) -> list[date]:
    d = Path(silver_root) / "entity"
    return sorted(date.fromisoformat(p.stem) for p in d.glob("*.parquet")) if d.exists() else []


# ---------------------------------------------------------------- top holder

@dataclass(frozen=True)
class Segment:
    top: int
    depth: int
    start: date
    end: date  # exclusive; FOREVER while open


def _union(intervals: list[tuple[date, date]]) -> list[tuple[date, date]]:
    out: list[list[date]] = []
    for s, e in sorted(intervals):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def _gaps(start: date, end: date, covered: list[tuple[date, date]]) -> list[tuple[date, date]]:
    gaps, cursor = [], start
    for s, e in covered:
        if e <= cursor or s >= end:
            continue
        if s > cursor:
            gaps.append((cursor, min(s, end)))
        cursor = max(cursor, e)
        if cursor >= end:
            break
    if cursor < end:
        gaps.append((cursor, end))
    return gaps


def _sccs(nodes: set[int], up: dict[int, list[int]]) -> list[list[int]]:
    """Strongly connected components of the parent graph (iterative Tarjan), ignoring time."""
    index: dict[int, int] = {}
    low: dict[int, int] = {}
    on_stack: set[int] = set()
    stack: list[int] = []
    out: list[list[int]] = []
    counter = 0
    for root in sorted(nodes):
        if root in index:
            continue
        work = [(root, iter(up.get(root, ())))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter
                    counter += 1
                    stack.append(w)
                    on_stack.add(w)
                    work.append((w, iter(up.get(w, ()))))
                    advanced = True
                    break
                if w in on_stack:
                    low[v] = min(low[v], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                out.append(comp)
    return out


def _cut_temporal_cycles(parents: dict[int, list[tuple[int, date, date]]], comp: list[int]) -> set[int]:
    """Find loops inside one component whose edges all hold at the same time.

    Each such loop is reported and its closing edge is cut for the overlapping
    window only, so control outside that window is kept. Repeats until none is left.
    """
    members = set(comp)
    found: set[int] = set()

    def search(node: int, lo: date, hi: date, path: tuple[int, ...]):
        for i, (p, s, e) in enumerate(parents.get(node, [])):
            if p not in members:
                continue
            a, b = max(s, lo), min(e, hi)
            if a >= b:
                continue
            if p in path:
                return node, i, a, b, path[path.index(p):]
            hit = search(p, a, b, path + (p,))
            if hit:
                return hit
        return None

    changed = True
    while changed:
        changed = False
        for start in sorted(members):
            hit = search(start, date.min, FOREVER, (start,))
            if not hit:
                continue
            node, i, a, b, loop = hit
            found.update(loop)
            p, s, e = parents[node].pop(i)
            parents[node].extend((p, x, y) for x, y in ((s, a), (b, e)) if x < y)
            changed = True
            break
    return found


def top_holders(edges: list[tuple[int, int, date, date | None]]) -> tuple[list[tuple], list[int]]:
    """Top-tier controllers from direct controlling edges (parent, offspring, valid_from, valid_to).

    Returns (rows of (id_rssd, top_holder_rssd, depth, valid_from, valid_to), entities
    on a control cycle). ``valid_to`` is exclusive and None while open. An entity
    with no controlling parent over a range is its own top there and gets no row.

    A loop counts as a cycle only when all its edges hold at the same time; a bank that
    owned its holding company in one decade and was owned by it in a later one is not
    a cycle. Edges in a true cycle are dropped for the overlapping window only.
    """
    parents: dict[int, list[tuple[int, date, date]]] = {}
    for p, o, s, e in edges:
        if p == o:
            continue
        parents.setdefault(o, []).append((p, s, e or FOREVER))
    nodes = set(parents) | {p for ps in parents.values() for p, _, _ in ps}
    up = {o: sorted({p for p, _, _ in ps}) for o, ps in parents.items()}
    cycles: set[int] = set()
    looped: set[int] = set()
    for comp in _sccs(nodes, up):
        if len(comp) > 1:
            looped.update(comp)
            cycles |= _cut_temporal_cycles(parents, comp)
    coverage = {o: _union([(s, e) for _, s, e in ps]) for o, ps in parents.items()}

    # Nodes from which a component with a loop can be reached need windowed walks;
    # every other node's ancestry is acyclic, so its full history is memoised once.
    tainted: dict[int, bool] = {}

    def is_tainted(n: int) -> bool:
        if n in tainted:
            return tainted[n]
        tainted[n] = n in looped
        if not tainted[n]:
            tainted[n] = any(is_tainted(p) for p in up.get(n, ()))
        return tainted[n]

    full: dict[int, list[Segment]] = {}
    windowed: dict[tuple[int, date, date], list[Segment]] = {}

    def clip(segs: list[Segment], lo: date, hi: date) -> list[Segment]:
        return [Segment(g.top, g.depth, max(g.start, lo), min(g.end, hi))
                for g in segs if max(g.start, lo) < min(g.end, hi)]

    def compute(node: int, lo: date, hi: date) -> list[Segment]:
        segs: list[Segment] = []
        for p, s, e in parents.get(node, []):
            a, b = max(s, lo), min(e, hi)
            if a >= b:
                continue
            segs.extend(Segment(g.top, g.depth + 1, g.start, g.end) for g in walk(p, a, b))
            segs.extend(Segment(p, 1, g_lo, g_hi) for g_lo, g_hi in _gaps(a, b, coverage.get(p, [])))
        return segs

    def walk(node: int, lo: date, hi: date) -> list[Segment]:
        if not is_tainted(node):
            if node not in full:
                full[node] = compute(node, date.min, FOREVER)
            return clip(full[node], lo, hi)
        key = (node, lo, hi)
        if key not in windowed:
            windowed[key] = compute(node, lo, hi)
        return windowed[key]

    rows = []
    for node in sorted(parents):
        merged: dict[tuple[int, int], list[tuple[date, date]]] = {}
        for seg in walk(node, date.min, FOREVER):
            merged.setdefault((seg.top, seg.depth), []).append((seg.start, seg.end))
        for (top, depth), ivs in sorted(merged.items()):
            for s, e in _union(ivs):
                rows.append((node, top, depth, s, None if e == FOREVER else e))
    return sorted(rows, key=lambda r: (r[0], r[3], r[1])), sorted(cycles)


# ---------------------------------------------------------------- builders

def _codes(con: duckdb.DuckDBPyConnection) -> None:
    for name, codes in CODE_TABLES.items():
        key_type = pa.string() if all(isinstance(k, str) for k in codes) else pa.int64()
        con.register(f"code_{name}", pa.table({"code": pa.array(list(codes), key_type),
                                               "description": pa.array(list(codes.values()), pa.string())}))


def _entity_changes(con, prev: date, cur: date, silver_root: Path) -> str:
    """SQL for entity inserts, removals and tracked-attribute changes between two snapshots."""
    p, c = silver_path(silver_root, "entity", prev), silver_path(silver_root, "entity", cur)
    unions = " union all ".join(
        f"select '{col}' as column_name, cast(o.{col} as varchar) as old_value, cast(n.{col} as varchar) as new_value, "
        f"n.id_rssd from o join n using (id_rssd) where o.{col} is distinct from n.{col}"
        for col in ENTITY_SPEC.tracked
    )
    return f"""
        with o as (select * from read_parquet('{p}')), n as (select * from read_parquet('{c}'))
        select 'entity_added' as change_type, n.id_rssd, cast(null as varchar) as relationship_key,
               null as column_name, null as old_value, n.legal_name as new_value from n anti join o using (id_rssd)
        union all
        select 'entity_removed', o.id_rssd, null, null, o.legal_name, null from o anti join n using (id_rssd)
        union all
        select case when column_name = 'status' and new_value = 'closed' then 'entity_closed'
                    else 'entity_attribute_changed' end,
               id_rssd, null, column_name, old_value, new_value
        from ({unions})
    """


REL_COMPARED = ("valid_to", "reln_lvl", "ctrl_ind", "pct_equity", "pct_equity_bracket", "equity_ind",
                "reg_ind", "fc_ind")


def _relationship_changes(prev: date, cur: date, silver_root: Path) -> str:
    """SQL for relationship rows added, removed, ended or revised between two snapshots.

    A row whose ``valid_from`` is before the earlier snapshot, but which that snapshot
    did not have, is a back-dated addition: the Fed recorded it late or corrected it.
    An end date before the earlier snapshot is likewise a back-dated end.
    """
    p, c = silver_path(silver_root, "relationship", prev), silver_path(silver_root, "relationship", cur)
    unions = " union all ".join(
        f"select '{col}' as column_name, cast(o.{col} as varchar) as old_value, cast(n.{col} as varchar) as new_value, "
        f"n.offspring_rssd, n.relationship_key, o.valid_to as old_to, n.valid_to as new_to "
        f"from o join n using (relationship_key) where o.{col} is distinct from n.{col}"
        for col in REL_COMPARED
    )
    return f"""
        with o as (select * from read_parquet('{p}')), n as (select * from read_parquet('{c}')),
        diffs as ({unions})
        select case when n.valid_from < date '{prev}' then 'relationship_added_backdated'
                    else 'relationship_added' end as change_type,
               n.offspring_rssd as id_rssd, n.relationship_key, null as column_name, null as old_value,
               concat(n.parent_rssd, ' -> ', n.offspring_rssd, ' from ', n.valid_from) as new_value
        from n anti join o using (relationship_key)
        union all
        select 'relationship_removed', o.offspring_rssd, o.relationship_key, null,
               concat(o.parent_rssd, ' -> ', o.offspring_rssd, ' from ', o.valid_from), null
        from o anti join n using (relationship_key)
        union all
        select case when column_name = 'valid_to' and old_to is null and new_to >= date '{prev}' then 'relationship_ended'
                    when column_name = 'valid_to' and old_to is null then 'relationship_ended_backdated'
                    else 'relationship_revised' end,
               offspring_rssd, relationship_key, column_name, old_value, new_value
        from diffs
    """


def build_gold(silver_root: Path, gold_root: Path) -> dict:
    snaps = silver_snapshots(silver_root)
    if not snaps:
        raise FileNotFoundError(f"no silver snapshots under {silver_root}")
    latest = snaps[-1]
    con = duckdb.connect()
    _codes(con)
    tables: dict[str, pa.Table] = {}

    hist = Path(silver_root) / HISTORY_FILE
    tables["dim_entity"] = con.sql(f"""
        select h.* exclude (attr_hash), et.description as entity_type_desc,
               ct.description as charter_type_desc, rt.description as reason_term_desc
        from read_parquet('{hist}') h
        left join code_entity_type et on et.code = h.entity_type
        left join code_charter_type ct on ct.code = h.charter_type_cd
        left join code_reason_term rt on rt.code = h.reason_term_cd
        order by id_rssd, valid_from
    """).to_arrow_table()

    rel = silver_path(silver_root, "relationship", latest)
    tables["fact_ownership"] = con.sql(f"""
        select relationship_key, parent_rssd, offspring_rssd, valid_from, valid_to, is_current,
               reln_lvl, reln_lvl_desc, ctrl_ind, ctrl_desc, controlled, pct_equity, pct_equity_bracket,
               equity_ind, equity_ind_desc, reg_ind, reg_ind_desc, fc_ind, fc_ind_desc,
               reason_term_reln, reason_term_reln_desc, other_basis_ind, other_basis_ind_desc, snapshot_date
        from read_parquet('{rel}') order by offspring_rssd, parent_rssd, valid_from
    """).to_arrow_table()

    edges = con.sql(f"""
        select parent_rssd, offspring_rssd, valid_from, valid_to from read_parquet('{rel}')
        where reln_lvl = 1 and ctrl_ind = 1
    """).fetchall()
    rows, cycles = top_holders(edges)
    tables["fact_top_holder"] = pa.table({
        "id_rssd": pa.array([r[0] for r in rows], pa.int64()),
        "top_holder_rssd": pa.array([r[1] for r in rows], pa.int64()),
        "depth": pa.array([r[2] for r in rows], pa.int32()),
        "valid_from": pa.array([r[3] for r in rows], pa.date32()),
        "valid_to": pa.array([r[4] for r in rows], pa.date32()),
        "is_current": pa.array([r[4] is None for r in rows], pa.bool_()),
        "snapshot_date": pa.array([latest] * len(rows), pa.date32()),
    })

    ent = silver_path(silver_root, "entity", latest)
    tr = silver_path(silver_root, "transformation", latest)
    tables["fact_structure_event"] = con.sql(f"""
        select t.event_key, t.event_date, t.predecessor_rssd, p.legal_name as predecessor_name,
               t.successor_rssd, s.legal_name as successor_name, t.trnsfm_cd, t.trnsfm_desc,
               t.acct_method, t.acct_method_desc, t.is_failure, t.snapshot_date
        from read_parquet('{tr}') t
        left join read_parquet('{ent}') p on p.id_rssd = t.predecessor_rssd
        left join read_parquet('{ent}') s on s.id_rssd = t.successor_rssd
        order by event_date, predecessor_rssd
    """).to_arrow_table()

    change_sql = [
        f"select date '{cur}' as snapshot_date, date '{prev}' as previous_snapshot_date, * from ("
        f"({_entity_changes(con, prev, cur, silver_root)}) union all ({_relationship_changes(prev, cur, silver_root)}))"
        for prev, cur in zip(snaps, snaps[1:])
    ]
    empty = ("select null::date as snapshot_date, null::date as previous_snapshot_date, null::varchar as change_type, "
             "null::bigint as id_rssd, null::varchar as relationship_key, null::varchar as column_name, "
             "null::varchar as old_value, null::varchar as new_value where false")
    tables["fact_entity_change"] = con.sql(
        "select * from (" + " union all ".join(change_sql or [empty]) + ") order by all"
    ).to_arrow_table().cast(pa.schema([
        ("snapshot_date", pa.date32()), ("previous_snapshot_date", pa.date32()), ("change_type", pa.string()),
        ("id_rssd", pa.int64()), ("relationship_key", pa.string()), ("column_name", pa.string()),
        ("old_value", pa.string()), ("new_value", pa.string()),
    ]))

    con.register("fo", tables["fact_ownership"])
    con.register("de", tables["dim_entity"])
    lo, hi = con.sql(f"""
        select least(min(valid_from), (select min(valid_from) from de)),
               greatest(max(coalesce(valid_to, date '{latest}')), date '{latest}')
        from fo
    """).fetchone()
    lo, hi = lo or latest, hi or latest
    tables["dim_date"] = con.sql(f"""
        select cast(strftime(d, '%Y%m%d') as integer) as date_key, cast(d as date) as date,
               year(d) as year, quarter(d) as quarter, month(d) as month, day(d) as day,
               isodow(d) as iso_day_of_week, d = last_day(d) and month(d) in (3, 6, 9, 12) as is_quarter_end
        from range(date '{date(lo.year, 1, 1)}', date '{date(hi.year, 12, 31)}' + interval 1 day, interval 1 day) r(d)
    """).to_arrow_table()

    out = Path(gold_root)
    out.mkdir(parents=True, exist_ok=True)
    for name in GOLD_TABLES:
        pq.write_table(tables[name], out / f"{name}.parquet")
    return {"latest_snapshot": latest.isoformat(), "snapshots": [s.isoformat() for s in snaps],
            "rows": {k: v.num_rows for k, v in tables.items()}, "control_cycles": cycles}
