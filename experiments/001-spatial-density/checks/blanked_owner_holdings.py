"""Counts only: do the blanked owners hold enough to look like businesses?

Owner and licensee names are blanked where the entity type (ASR) or applicant type
(ULS) is Individual or missing (DHK, 2026-12-05). This check sizes those blanked
owners by how much they hold, so a rule for publishing business names can be chosen
from numbers. It also measures the attention line of the mailing address.

Run on lobster from the experiment folder, with the data folder as the argument:

    cd /home/dhk/src/ce-publish/experiments/001-spatial-density
    uv run python checks/blanked_owner_holdings.py \\
        /home/dhk/src/computational-experiments/experiments/001-spatial-density/data

It reads the newest bronze snapshot (names and attention live only in private bronze)
and writes nothing. Every printed value goes through ``emit``, which takes numbers
only, so no name, address, FRN or attention text can reach the output.

Owner identity: the FRN where one is filed, otherwise the normalized name. Holdings:
distinct ASR registrations (structures) or distinct ULS licences, newest snapshot.
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb

BUCKETS = ((1, 1, "1"), (2, 2, "2"), (3, 5, "3 to 5"), (6, 10, "6 to 10"), (11, 50, "11 to 50"), (51, None, "51+"))
THRESHOLDS = (2, 5, 10, 25)
PARETO_SHARE = 0.80


def emit(label: str, value) -> None:
    """Print one count. Refuses anything that isn't a number, so no text value can print."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"emit takes numbers only, got {type(value).__name__} for {label!r}")
    print(f"  {label}: {value:.1f}%" if isinstance(value, float) else f"  {label}: {value}")


def emit_share(label: str, part: int, whole: int) -> None:
    emit(label, part)
    emit(f"{label} (share)", 100.0 * part / whole if whole else 0.0)


def _norm(expr: str) -> str:
    """Upper case, letters and digits only, single spaces."""
    return f"trim(regexp_replace(upper(coalesce(cast({expr} as varchar), '')), '[^A-Z0-9]+', ' ', 'g'))"


def _blank(expr: str) -> str:
    return f"nullif(trim(cast({expr} as varchar)), '')"


def _name(alias: str) -> str:
    person = f"concat_ws(' ', {_blank(alias + '.first_name')}, {_blank(alias + '.mi')}, " \
             f"{_blank(alias + '.last_name')}, {_blank(alias + '.suffix')})"
    return f"coalesce({_blank(alias + '.entity_name')}, nullif({person}, ''))"


def latest_snapshot(table_dir: Path) -> str | None:
    snaps = sorted(p.name for p in table_dir.glob("????-??-??") if p.is_dir()) if table_dir.is_dir() else []
    return snaps[-1] if snaps else None


def asr_rows(con, data: Path) -> str | None:
    bronze = data / "bronze"
    snap = latest_snapshot(bronze / "reg_en")
    if not snap or not (bronze / "reg_ra" / snap).is_dir():
        return None
    con.sql(f"""
        create or replace temp view asr_rows as
        with ra as (
            select distinct registration_number, unique_system_identifier
            from read_parquet('{bronze}/reg_ra/{snap}/*.parquet')
            where {_blank('registration_number')} is not null
        )
        select ra.registration_number as holding_id, en.entity_type_code as type_code, en.frn,
               {_name('en')} as owner_name, en.attention as attention
        from ra join read_parquet('{bronze}/reg_en/{snap}/*.parquet') en using (unique_system_identifier)
        where en.entity_type = 'O'
        qualify row_number() over (partition by ra.registration_number order by en._line_number) = 1
    """)
    return snap


def uls_rows(con, data: Path) -> str | None:
    bronze = data / "uls" / "bronze"
    snap = latest_snapshot(bronze / "uls_en")
    if not snap:
        return None
    con.sql(f"""
        create or replace temp view uls_rows as
        select en.unique_system_identifier as holding_id, en.applicant_type_code as type_code, en.frn,
               {_name('en')} as owner_name, en.attention_line as attention
        from read_parquet('{bronze}/uls_en/{snap}/*.parquet', union_by_name = true) en
        where en.entity_type = 'L' and en.unique_system_identifier is not null
        qualify row_number() over (partition by en.unique_system_identifier order by en._line_number) = 1
    """)
    return snap


def prepare(con, rows: str) -> None:
    """Typed, keyed rows and per-owner holdings for one source. Nothing here prints."""
    con.sql(f"""
        create or replace temp table r as
        select holding_id,
               (nullif(upper(trim(cast(type_code as varchar))), '') is null or upper(trim(cast(type_code as varchar))) = 'I') as blanked,
               case when {_blank('frn')} is not null then 'F:' || trim(cast(frn as varchar))
                    when {_norm('owner_name')} <> '' then 'N:' || {_norm('owner_name')}
                    else 'U:' || holding_id::varchar end as owner_key,
               {_blank('frn')} is not null as keyed_by_frn,
               {_norm('owner_name')} as name_n,
               {_norm('attention')} as att_n
        from {rows}
    """)
    con.sql("""
        create or replace temp table r2 as
        select *, list_filter(string_split(name_n, ' '), x -> length(x) >= 3) as name_words,
                  list_filter(string_split(att_n, ' '), x -> x <> '') as att_words,
                  list_filter(string_split(name_n, ' '), x -> x <> '') as name_tokens
        from r
    """)
    con.sql("""
        create or replace temp table oh as
        select owner_key, count(distinct holding_id) as h, bool_or(keyed_by_frn) as keyed_by_frn
        from r2 where blanked group by owner_key
    """)


def one(con, sql: str) -> tuple:
    return con.sql(sql).fetchone()


def report(con, label: str, unit: str, snap: str) -> None:
    print(f"\n{label} (newest bronze snapshot {snap}; holdings are {unit})")
    n_all, n_blank = one(con, "select count(*), count(*) filter (where blanked) from r2")
    emit(f"{unit} in snapshot", n_all)
    emit_share(f"{unit} with owner name blanked", n_blank, n_all)

    owners, total, by_name = one(con, "select count(*), coalesce(sum(h), 0)::bigint, "
                                      "count(*) filter (where not keyed_by_frn) from oh")
    print(" blanked owners")
    emit("owners", owners)
    emit(f"{unit} held", total)
    emit("owners with no FRN (keyed by normalized name)", by_name)
    mixed = one(con, "select count(*) from oh where owner_key in "
                     "(select owner_key from r2 where not blanked)")[0]
    emit("owners whose FRN or name also holds published (typed) rows", mixed)

    print(" holdings histogram (owners | holdings)")
    for lo, hi, name in BUCKETS:
        cond = f"h >= {lo}" + (f" and h <= {hi}" if hi else "")
        o, s = one(con, f"select count(*), coalesce(sum(h), 0)::bigint from oh where {cond}")
        emit(f"{name}: owners", o)
        emit_share(f"{name}: {unit}", s, total)

    print(f" pareto cut at {int(PARETO_SHARE * 100)}% of blanked {unit}")
    cut_owners, cut_min, cut_sum = one(con, f"""
        select count(*), coalesce(min(h), 0), coalesce(sum(h), 0)::bigint from (
            select h, coalesce(sum(h) over (order by h desc, owner_key
                                            rows between unbounded preceding and 1 preceding), 0) as before,
                   sum(h) over () as total
            from oh) where before < {PARETO_SHARE} * total
    """)
    emit_share("owners in the cut", cut_owners, owners)
    emit("smallest holding inside the cut", cut_min)
    emit_share(f"{unit} covered by the cut", cut_sum, total)

    print(f" fixed threshold: unblank owners holding at least N {unit}")
    for n in THRESHOLDS:
        o, s = one(con, f"select count(*), coalesce(sum(h), 0)::bigint from oh where h >= {n}")
        emit_share(f"N={n}: owners", o, owners)
        emit_share(f"N={n}: blanked {unit} unblanked", s, total)

    print(" attention line")
    a_all, a_pub, pub = one(con, "select count(*) filter (where att_n <> ''), "
                                 "count(*) filter (where att_n <> '' and not blanked), "
                                 "count(*) filter (where not blanked) from r2")
    emit_share(f"{unit} with attention present (all)", a_all, n_all)
    emit_share(f"published-name {unit} with attention present", a_pub, pub)
    a_bl, eq, subset, shares = one(con, """
        select count(*) filter (where att_n <> ''),
               count(*) filter (where att_n <> '' and name_n <> '' and att_n = name_n),
               count(*) filter (where att_n <> '' and len(name_tokens) > 0
                                and list_has_all(att_words, name_tokens)),
               count(*) filter (where att_n <> '' and list_has_any(att_words, name_words))
        from r2 where blanked
    """)
    emit_share(f"blanked {unit} with attention present", a_bl, n_blank)
    emit_share("  of those, attention equals the blanked name", eq, a_bl)
    emit_share("  of those, attention contains every word of the blanked name", subset, a_bl)
    emit_share("  of those, attention shares a word (3+ letters) with the blanked name", shares, a_bl)
    for n in THRESHOLDS:
        a_n, s_n = one(con, f"""
            select count(*) filter (where att_n <> ''),
                   count(*) filter (where att_n <> '' and list_has_any(att_words, name_words))
            from r2 where blanked and owner_key in (select owner_key from oh where h >= {n})
        """)
        emit(f"N={n}: unblanked {unit} with attention present", a_n)
        emit(f"N={n}:   of those, attention shares a word with the name", s_n)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: blanked_owner_holdings.py <data folder>", file=sys.stderr)
        return 2
    data = Path(argv[1]).resolve()
    con = duckdb.connect()  # in memory; reads parquet, writes nothing
    found = False
    for label, unit, build in (("ASR structures", "structures", asr_rows), ("ULS licences", "licences", uls_rows)):
        snap = build(con, data)
        if not snap:
            print(f"\n{label}: no bronze snapshot found under the data folder, skipped")
            continue
        found = True
        prepare(con, "asr_rows" if build is asr_rows else "uls_rows")
        report(con, label, unit, snap)
    return 0 if found else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
