"""Silver: typed, decoded NIC tables, a rejects table, and the entity SCD2 history.

Per snapshot (``silver/<table>/<date>.parquet``):

* ``entity``: one row per ``ID_RSSD`` across the active, closed and branch files.
* ``relationship``: one row per relationship version, with the source's own
  ``valid_from``/``valid_to`` (exclusive; null while current).
* ``transformation``: one row per structure event (merger, split, sale, failure).
* ``rejects``: every value that failed to parse, and every row left out, with why.

Cumulative: ``silver/entity_history_scd2.parquet`` (observed SCD Type 2 merge).

Phone, fax and email columns are never carried. Street address lines and ZIP are
kept only for depository institutions and branches (design note, section 4).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from . import scd2
from .bronze import bronze_path
from .schema import (ADDRESS_COLUMNS, ATTR, CODE_TABLES, CONTACT_PATTERNS, DEPOSITORY_CHARTERS, REL,
                     TRANS)

TS_FORMATS = ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d", "%m/%d/%Y %H:%M:%S",
              "%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y", "%Y%m%d"]
TS_LIST = "[" + ", ".join(f"'{f}'" for f in TS_FORMATS) + "]"

ENTITY_SPEC = scd2.SCD2Spec(
    name="entity",
    key=("id_rssd",),
    tracked=("legal_name", "entity_type", "charter_type_cd", "primary_federal_regulator", "bhc_ind",
             "fhc_ind", "status", "reason_term_cd", "city", "state", "head_office_rssd", "fdic_cert"),
    carried=("source_valid_from",),
)

for _aliases in ATTR.values():
    for _a in _aliases:
        assert not any(p in _a for p in CONTACT_PATTERNS), f"contact column {_a} mapped into silver"


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class Cols:
    """Resolve logical columns to the source names present in one bronze table."""

    def __init__(self, present: list[str], mapping: dict[str, tuple[str, ...]]):
        self.present = set(present)
        self.mapping = mapping
        self.used: dict[str, str] = {}

    def __call__(self, logical: str) -> str:
        for alias in self.mapping[logical]:
            if alias in self.present:
                self.used[logical] = alias
                return _q(alias)
        return "cast(null as varchar)"

    def missing(self) -> list[str]:
        return [k for k in self.mapping if not any(a in self.present for a in self.mapping[k])]

    def unmapped(self, lineage: tuple[str, ...]) -> list[str]:
        known = {a for aliases in self.mapping.values() for a in aliases}
        return sorted(self.present - known - set(lineage))


# Typed expressions. ``{x}`` is the raw text expression.
def t_int(x: str) -> str:
    return f"try_cast({x} as bigint)"


def t_id(x: str) -> str:
    """Identifier where 0 means none: null for 0, parsed otherwise."""
    return f"nullif(try_cast({x} as bigint), 0)"


def t_dbl(x: str) -> str:
    return f"try_cast({x} as double)"


def t_bool(x: str) -> str:
    return f"case try_cast({x} as integer) when 1 then true when 0 then false end"


def t_text(x: str) -> str:
    return f"nullif(trim({x}), '')"


def _null_date_raw(x: str) -> str:
    """Raw date text that means 'no date': 0, all zeros, or the 9999-12-31 end-of-time sentinel."""
    return (f"({x} is null or trim({x}) in ('0', '00000000') or {x} like '9999%' "
            f"or {x} like '%/9999%' or {x} like '12/31/9999%')")


def t_date(int_x: str, ts_x: str) -> tuple[str, str]:
    """(raw, typed) for a date given as YYYYMMDD integer text and/or timestamp text."""
    raw = f"coalesce({int_x}, {ts_x})"
    typed = (f"coalesce(case when not {_null_date_raw(int_x)} then cast(try_strptime({int_x}, '%Y%m%d') as date) end, "
             f"case when not {_null_date_raw(ts_x)} then cast(try_strptime({ts_x}, {TS_LIST}) as date) end)")
    # A sentinel is a legitimate null, not a reject.
    raw_for_reject = f"case when {_null_date_raw(int_x)} and {_null_date_raw(ts_x)} then null else {raw} end"
    return raw_for_reject, typed


def _typed_select(c: Cols, specs: list[tuple[str, str, str | None]]) -> tuple[str, list[str]]:
    """specs: (out, raw_sql, typed_sql or None for plain text). Returns select list and out names."""
    parts, outs = [], []
    for out, raw, typed in specs:
        parts.append(f"{raw} as {_q('__raw__' + out)}")
        parts.append(f"{typed if typed else t_text(raw)} as {_q(out)}")
        outs.append(out)
    return ",\n            ".join(parts), outs


def _int_spec(c: Cols, out: str, logical: str, fn=t_int):
    x = c(logical)
    # For identifiers, 0 means "none": a legitimate null, not a reject.
    raw = f"nullif(trim({x}), '0')" if fn is t_id else x
    return (out, raw, fn(x))


def _date_spec(c: Cols, out: str, int_logical: str, ts_logical: str):
    raw, typed = t_date(c(int_logical), c(ts_logical))
    return (out, raw, typed)


def _rejects_sql(table: str, outs: list[str], extra: str = "") -> str:
    parts = [
        f"select '{table}' as table_name, '{o}' as column_name, source_line, nic_file, "
        f"{_q('__raw__' + o)} as raw_value, 'unparseable' as reason from t "
        f"where {_q('__raw__' + o)} is not null and {_q(o)} is null"
        for o in outs
    ]
    return " union all ".join(parts) + (f" union all {extra}" if extra else "")


def _code_tables(con: duckdb.DuckDBPyConnection) -> None:
    for name, codes in CODE_TABLES.items():
        key_type = pa.string() if all(isinstance(k, str) for k in codes) else pa.int64()
        con.register(f"code_{name}", pa.table({"code": pa.array(list(codes), key_type),
                                               "description": pa.array(list(codes.values()), pa.string())}))


def _write(table: pa.Table, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path)


REJECT_SCHEMA = "table_name varchar, column_name varchar, source_line bigint, nic_file varchar, raw_value varchar, reason varchar"


def build_entity(con, bronze: Path) -> tuple[pa.Table, pa.Table, dict]:
    con.execute(f"create or replace temp view b as select * from read_parquet('{bronze}')")
    present = [r[0] for r in con.execute("describe b").fetchall()]
    c = Cols(present, ATTR)
    specs = [
        _int_spec(c, "id_rssd", "id_rssd", t_id),
        _date_spec(c, "source_valid_from", "start_int", "start_ts"),
        _date_spec(c, "source_valid_to", "end_int", "end_ts"),
        ("legal_name", c("legal_name"), None),
        ("short_name", c("short_name"), None),
        ("entity_type", c("entity_type"), f"upper(nullif(trim({c('entity_type')}), ''))"),
        _int_spec(c, "charter_type_cd", "charter_type_cd"),
        ("primary_federal_regulator", c("primary_federal_regulator"),
         f"upper(nullif(trim({c('primary_federal_regulator')}), ''))"),
        _int_spec(c, "bhc_ind", "bhc_ind"),
        _int_spec(c, "fhc_ind", "fhc_ind"),
        _int_spec(c, "broad_reg_cd", "broad_reg_cd"),
        _int_spec(c, "est_type_cd", "est_type_cd"),
        _int_spec(c, "org_type_cd", "org_type_cd"),
        _int_spec(c, "reason_term_cd", "reason_term_cd"),
        _date_spec(c, "exist_term_date", "exist_term_int", "exist_term_ts"),
        _date_spec(c, "open_date", "open_int", "open_ts"),
        _int_spec(c, "head_office_rssd", "head_office_rssd", t_id),
        _int_spec(c, "fdic_cert", "fdic_cert", t_id),
        _int_spec(c, "occ_id", "occ_id", t_id),
        _int_spec(c, "ncua_id", "ncua_id", t_id),
        ("lei", f"nullif(trim({c('lei')}), '0')", f"case when trim({c('lei')}) in ('', '0') then null else upper(trim({c('lei')})) end"),
        ("city", c("city"), None),
        ("state", c("state"), None),
        ("country", c("country"), None),
        ("street_line1", c("street_line1"), None),
        ("street_line2", c("street_line2"), None),
        ("zip", c("zip"), None),
    ]
    sel, outs = _typed_select(c, specs)
    rx = ", ".join(_q('__raw__' + o) for o in outs)
    con.execute(f"create or replace temp table t as select source_line, nic_file, snapshot_date,\n            {sel}\n        from b")
    deps = ", ".join(str(d) for d in DEPOSITORY_CHARTERS)
    keeps_address = f"(charter_type_cd in ({deps}) or nic_file = 'branch' or est_type_cd > 1)"
    addr = ", ".join(f"case when {keeps_address} then {a} end as {a}" for a in ADDRESS_COLUMNS)
    entity = con.sql(f"""
        with typed as (
            select * exclude ({rx}),
                   case nic_file when 'active' then 'active' when 'closed' then 'closed' else 'branch' end as status
            from t where id_rssd is not null
        ),
        ranked as (
            select *, count(*) over (partition by id_rssd) as source_rows
            from typed
            qualify row_number() over (
                partition by id_rssd
                order by case status when 'active' then 1 when 'branch' then 2 else 3 end,
                         source_valid_from desc nulls last, source_line) = 1
        )
        select r.* exclude ({', '.join(ADDRESS_COLUMNS)}, nic_file), {addr},
               et.description as entity_type_desc, ct.description as charter_type_desc,
               es.description as est_type_desc, rt.description as reason_term_desc,
               bh.description as bhc_ind_desc, fh.description as fhc_ind_desc
        from ranked r
        left join code_entity_type et on et.code = r.entity_type
        left join code_charter_type ct on ct.code = r.charter_type_cd
        left join code_est_type es on es.code = r.est_type_cd
        left join code_reason_term rt on rt.code = r.reason_term_cd
        left join code_bhc_ind bh on bh.code = r.bhc_ind
        left join code_fhc_ind fh on fh.code = r.fhc_ind
        order by id_rssd
    """).to_arrow_table()
    rejects = con.sql(_rejects_sql("entity", outs,
        "select 'entity', 'id_rssd', source_line, nic_file, null, 'row dropped: no valid ID_RSSD' from t where id_rssd is null"
    )).to_arrow_table()
    dupes = con.sql("select count(*) from (select id_rssd from t where id_rssd is not null group by 1 having count(*) > 1)").fetchone()[0]
    report = {"rows": entity.num_rows, "rssd_in_more_than_one_row": dupes,
              "missing_columns": c.missing(), "unmapped_columns": c.unmapped(("snapshot_date", "nic_file", "source_file", "source_sha256", "source_line", "_extra_fields"))}
    return entity, rejects, report


def build_relationship(con, bronze: Path) -> tuple[pa.Table, pa.Table, dict]:
    con.execute(f"create or replace temp view b as select * from read_parquet('{bronze}')")
    present = [r[0] for r in con.execute("describe b").fetchall()]
    c = Cols(present, REL)
    specs = [
        _int_spec(c, "parent_rssd", "parent_rssd", t_id),
        _int_spec(c, "offspring_rssd", "offspring_rssd", t_id),
        _date_spec(c, "valid_from", "start_int", "start_ts"),
        _date_spec(c, "valid_to", "end_int", "end_ts"),
        _int_spec(c, "reln_lvl", "reln_lvl"),
        _int_spec(c, "ctrl_ind", "ctrl_ind"),
        _int_spec(c, "pct_equity", "pct_equity", t_dbl),
        ("pct_equity_bracket", c("pct_equity_bracket"), None),
        _int_spec(c, "equity_ind", "equity_ind"),
        _int_spec(c, "reg_ind", "reg_ind"),
        _int_spec(c, "fc_ind", "fc_ind"),
        _int_spec(c, "reason_term_reln", "reason_term_reln"),
        _int_spec(c, "other_basis_ind", "other_basis_ind"),
    ]
    sel, outs = _typed_select(c, specs)
    rx = ", ".join(_q('__raw__' + o) for o in outs)
    con.execute(f"create or replace temp table t as select source_line, nic_file, snapshot_date,\n            {sel}\n        from b")
    required = "parent_rssd is not null and offspring_rssd is not null and valid_from is not null"
    valid = f"{required} and (valid_to is null or valid_to >= valid_from)"
    rel = con.sql(f"""
        with typed as (select * exclude ({rx}, nic_file) from t where {valid}),
        keyed as (
            select md5(concat_ws('|', parent_rssd, offspring_rssd, valid_from, reln_lvl)) as relationship_key, *
            from typed
            qualify row_number() over (partition by parent_rssd, offspring_rssd, valid_from, reln_lvl
                                       order by valid_to desc nulls first, source_line desc) = 1
        )
        select k.*, k.valid_to is null as is_current, ctrl_ind = 1 as controlled,
               rl.description as reln_lvl_desc, ci.description as ctrl_desc, ei.description as equity_ind_desc,
               ri.description as reg_ind_desc, fi.description as fc_ind_desc,
               tr.description as reason_term_reln_desc, ob.description as other_basis_ind_desc
        from keyed k
        left join code_reln_lvl rl on rl.code = k.reln_lvl
        left join code_ctrl_ind ci on ci.code = k.ctrl_ind
        left join code_equity_ind ei on ei.code = k.equity_ind
        left join code_reg_ind ri on ri.code = k.reg_ind
        left join code_fc_ind fi on fi.code = k.fc_ind
        left join code_reason_term_reln tr on tr.code = k.reason_term_reln
        left join code_other_basis_ind ob on ob.code = k.other_basis_ind
        order by offspring_rssd, parent_rssd, valid_from
    """).to_arrow_table()
    rejects = con.sql(_rejects_sql("relationship", outs, f"""
        select 'relationship', null, source_line, nic_file, null, 'row dropped: missing parent, offspring or start date'
        from t where not ({required})
        union all
        select 'relationship', 'valid_to', source_line, nic_file, cast(valid_to as varchar), 'row dropped: end before start'
        from t where {required} and valid_to < valid_from
    """)).to_arrow_table()
    dupes = con.sql(f"select count(*) - count(distinct (parent_rssd, offspring_rssd, valid_from, reln_lvl)) from t where {valid}").fetchone()[0]
    report = {"rows": rel.num_rows, "duplicate_versions_dropped": dupes, "missing_columns": c.missing(),
              "unmapped_columns": c.unmapped(("snapshot_date", "nic_file", "source_file", "source_sha256", "source_line", "_extra_fields"))}
    return rel, rejects, report


def build_transformation(con, bronze: Path) -> tuple[pa.Table, pa.Table, dict]:
    con.execute(f"create or replace temp view b as select * from read_parquet('{bronze}')")
    present = [r[0] for r in con.execute("describe b").fetchall()]
    c = Cols(present, TRANS)
    specs = [
        _int_spec(c, "predecessor_rssd", "predecessor_rssd", t_id),
        _int_spec(c, "successor_rssd", "successor_rssd", t_id),
        _date_spec(c, "event_date", "trans_int", "trans_ts"),
        _int_spec(c, "trnsfm_cd", "trnsfm_cd"),
        _int_spec(c, "acct_method", "acct_method"),
    ]
    sel, outs = _typed_select(c, specs)
    rx = ", ".join(_q('__raw__' + o) for o in outs)
    con.execute(f"create or replace temp table t as select source_line, nic_file, snapshot_date,\n            {sel}\n        from b")
    required = "predecessor_rssd is not null and event_date is not null"
    tr = con.sql(f"""
        with keyed as (
            select md5(concat_ws('|', predecessor_rssd, successor_rssd, event_date, trnsfm_cd)) as event_key,
                   * exclude ({rx}, nic_file)
            from t where {required}
            qualify row_number() over (partition by predecessor_rssd, successor_rssd, event_date, trnsfm_cd
                                       order by source_line) = 1
        )
        select k.*, tc.description as trnsfm_desc, am.description as acct_method_desc,
               coalesce(trnsfm_cd = 50, false) as is_failure
        from keyed k
        left join code_trnsfm tc on tc.code = k.trnsfm_cd
        left join code_acct_method am on am.code = k.acct_method
        order by event_date, predecessor_rssd
    """).to_arrow_table()
    rejects = con.sql(_rejects_sql("transformation", outs, f"""
        select 'transformation', null, source_line, nic_file, null, 'row dropped: missing predecessor or date'
        from t where not ({required})
    """)).to_arrow_table()
    report = {"rows": tr.num_rows, "missing_columns": c.missing(),
              "unmapped_columns": c.unmapped(("snapshot_date", "nic_file", "source_file", "source_sha256", "source_line", "_extra_fields"))}
    return tr, rejects, report


def silver_path(silver_root: Path, table: str, snapshot_date: date) -> Path:
    return Path(silver_root) / table / f"{snapshot_date.isoformat()}.parquet"


HISTORY_FILE = "entity_history_scd2.parquet"


def build_silver(bronze_root: Path, silver_root: Path, snapshot_date: date) -> dict:
    con = duckdb.connect()
    _code_tables(con)
    entity, rej_e, rep_e = build_entity(con, bronze_path(bronze_root, "attributes", snapshot_date))
    rel, rej_r, rep_r = build_relationship(con, bronze_path(bronze_root, "relationships", snapshot_date))
    tr, rej_t, rep_t = build_transformation(con, bronze_path(bronze_root, "transformations", snapshot_date))
    rejects = pa.concat_tables([r.cast(rej_e.schema) for r in (rej_e, rej_r, rej_t)])
    rejects = rejects.append_column("snapshot_date", pa.array([snapshot_date] * rejects.num_rows, pa.date32()))
    for name, table in (("entity", entity), ("relationship", rel), ("transformation", tr), ("rejects", rejects)):
        _write(table, silver_path(silver_root, name, snapshot_date))

    hist_path = Path(silver_root) / HISTORY_FILE
    history = pq.read_table(hist_path) if hist_path.exists() else None
    history = scd2.merge(ENTITY_SPEC, history, entity, snapshot_date)
    _write(history, hist_path)

    con.register("rj", rejects)
    by_reason = con.sql("select table_name, reason, count(*) from rj group by all order by all").fetchall()
    return {
        "entity": rep_e, "relationship": rep_r, "transformation": rep_t,
        "rejects": {"rows": rejects.num_rows, "by_table_and_reason": [list(r) for r in by_reason]},
        "entity_history_rows": history.num_rows,
    }
