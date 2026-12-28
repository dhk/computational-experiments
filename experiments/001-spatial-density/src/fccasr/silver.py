"""Silver: typed, validated tables and the SCD2 ownership and status histories.

Per snapshot (``<silver_root>/<table>/<snapshot_date>/data.parquet``):

* one typed table per bronze table (same name): blanks become nulls, numbers
  and dates are parsed, coordinates gain signed decimal ``latitude`` and
  ``longitude``. Contact details (:data:`BRONZE_ONLY`) are left out: they stay
  in bronze, which is private, because silver and gold are published;
* ``registration``: one current row per registration number, with its chosen
  point;
* ``rejects``: every value that failed to parse or failed a range check, and
  every contact record dropped for having too many fields (with no values).

Cumulative (``<silver_root>/<name>_history_scd2.parquet``): ownership and
status as SCD Type 2, see :mod:`fccasr.scd2`.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from . import contact, memtrace, scd2, withhold
from .schema import LAYOUTS, Field, all_tables

DATE_FORMATS = "['%m/%d/%Y', '%Y-%m-%d']"
# Fractional seconds need their own formats: strptime will not ignore a trailing
# ".186", so "2006-06-23 14:59:05.186" failed every pattern above it (%f takes 1 to 6 digits).
TIMESTAMP_FORMATS = ("['%m/%d/%Y %H:%M:%S', '%Y-%m-%d %H:%M:%S', '%m/%d/%Y %H:%M:%S.%f', "
                     "'%Y-%m-%d %H:%M:%S.%f', '%m/%d/%Y', '%Y-%m-%d']")

# Columns kept only in bronze (private). Silver and gold are published, so these
# never leave bronze. Applied to every entity, not only entity_type_code 'I':
# that code is self-reported, and a company's listed phone or email is often a
# named person's direct line. Names, city, state and FRN stay: they identify the
# owner, and ownership history is the point of the dataset. The attention line is
# published only where the name is (DHK, 2026-12-06); see :mod:`fccasr.withhold`.
BRONZE_ONLY = {
    "EN": ("phone", "fax", "internet_address", "street_address", "street_address2",
           "po_box", "zip_code"),
}
# Withheld together with the name.
WITHHELD_WITH_NAME = ("entity_name", "attention")

OWNER = scd2.SCD2Spec(
    name="owner",
    key=("registration_number",),
    tracked=("entity_type_code", "entity_type_other", "licensee_id", "entity_name", "first_name",
             "mi", "last_name", "suffix", "frn", "city", "state", "name_withheld"),
    carried=("unique_system_identifier",),
)
STATUS = scd2.SCD2Spec(
    name="status",
    key=("registration_number",),
    tracked=("status_code", "date_constructed", "date_dismantled"),
    carried=("unique_system_identifier", "application_purpose", "date_action", "date_issued"),
)
# An owner whose entity type is Individual, or missing, may be a person, so its name is
# withheld from the owner history and everything built on it (gold dim_owner, BigQuery,
# the map), unless the same filer also files as a business or holds at least
# withhold.PUBLISH_MIN_STRUCTURES structures. The entity type, FRN, city and state stay.
# Decided by DHK on 2026-12-05 and 2026-12-06; the rule lives in fccasr.withhold.
# A name that contains an email, a phone number or a PO box is withheld whatever the
# filer (#64, decided by DHK on 2026-12-07): see contact.py.
OWNER_NAME_FIELDS = ("entity_name", "first_name", "mi", "last_name", "suffix")
# Fields that name a person (a contact, a signer, someone in an FAA determination). They are
# null in every silver table, whatever the entity type, and stay only in private bronze.
PERSON_NAME_FIELDS = (
    "first_name", "mi", "middle_initial", "last_name", "suffix",
    "signature_first_name", "signature_middle_initial", "signature_last_name", "signature_suffix",
    "signature_first_or", "signature_mi_or", "signature_last_or", "signature_suffix_or",
)
BACKFILL_SOURCE = "backfill_application"
# Application outcomes that did not take effect. Assumption to verify against real files.
INEFFECTIVE_APPLICATION_STATUS = ("D", "W", "R", "P")


def silver_layout(record_type: str) -> tuple[Field, ...]:
    """The fields of a record type that silver keeps."""
    drop = set(BRONZE_ONLY.get(record_type, ()))
    return tuple(f for f in LAYOUTS[record_type] if f.name not in drop)


def typed_expr(field) -> str:
    raw = f"nullif(trim({field.name}), '')"
    kind = field.kind
    if kind == "int":
        return f"try_cast({raw} as bigint)"
    if kind == "decimal":
        return f"try_cast({raw} as decimal(18, {field.scale}))"
    if kind == "date":
        return f"try_strptime({raw}, {DATE_FORMATS})::date"
    if kind == "timestamp":
        return f"try_strptime({raw}, {TIMESTAMP_FORMATS})"
    return raw


def _dms(prefix: str, negative: str) -> str:
    return f"""
        (case when {prefix}_direction = '{negative}' then -1 else 1 end) *
        coalesce({prefix}_degrees + {prefix}_minutes / 60.0 + {prefix}_seconds / 3600.0,
                 {prefix}_total_seconds / 3600.0)
    """


def _write(table: pa.Table, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".parquet.tmp")
    pq.write_table(table, tmp, compression="zstd")
    tmp.replace(path)


def _bronze_path(bronze_root: Path, table: str, snap: date) -> Path:
    return Path(bronze_root) / table / snap.isoformat() / "data.parquet"


def publish_owner_keys(con: duckdb.DuckDBPyConnection, bronze_root: Path, snap: date) -> None:
    """Filers whose name is published although their entity type is Individual or missing.

    Built from this snapshot's current registrations (the same choice as
    ``build_registration``) and their owner records in bronze, where the person-name
    parts still exist. Registers ``published_filer_keys (filer_key, reason)``.
    """
    ra, en = _bronze_path(bronze_root, "reg_ra", snap), _bronze_path(bronze_root, "reg_en", snap)
    if not (ra.exists() and en.exists()):
        withhold.empty_published(con)
        return
    usi = "try_cast(nullif(trim(cast({0}.unique_system_identifier as varchar)), '') as bigint)"
    con.sql(f"""
        create or replace temp table published_filer_keys as
        with ra as (
            select trim(r.registration_number) as registration_number, {usi.format('r')} as usi
            from read_parquet('{ra}') r
            where nullif(trim(r.registration_number), '') is not null
              and coalesce(nullif(trim(r.archive_flag_code), ''), 'C') = 'C'
            qualify row_number() over (partition by trim(r.registration_number)
                                       order by try_cast(nullif(trim(cast(r.version as varchar)), '') as bigint)
                                                desc nulls last, r._line_number) = 1
        ),
        owners as (
            select ra.registration_number, {withhold.filer_key('en', "'reg_en:' || en._line_number")} as filer_key,
                   {withhold.type_withheld('en.entity_type_code')} as by_type
            from ra join read_parquet('{en}') en on {usi.format('en')} = ra.usi
            where trim(en.entity_type) = 'O' and en._source_field_count <= {len(LAYOUTS["EN"])}
            qualify row_number() over (partition by ra.registration_number order by en._line_number) = 1
        ),
        business as (select distinct filer_key from owners where not by_type)
        select filer_key, '{withhold.REASON_BUSINESS_TYPE}' as reason from business
        union all
        select filer_key, '{withhold.REASON_HOLDINGS}' from owners
        where by_type and filer_key not in (select filer_key from business)
        group by filer_key having count(distinct registration_number) >= {withhold.PUBLISH_MIN_STRUCTURES}
    """)


def build_typed(con: duckdb.DuckDBPyConnection, bronze_root: Path, silver_root: Path, snap: date) -> dict:
    """Type every bronze table for one snapshot; register each as a view named after it."""
    counts, rejects = {}, []
    publish_owner_keys(con, bronze_root, snap)
    for tname, _family, rt in all_tables():
        src = _bronze_path(bronze_root, tname, snap)
        if not src.exists():
            continue
        layout = LAYOUTS[rt]
        # A record with more fields than its layout has a stray separator, so its
        # values are shifted: in a record with contact details, a phone or email
        # could land in a published column. Such records are dropped from silver.
        guard = (f"where _source_field_count <= {len(layout)}" if rt in BRONZE_ONLY else "")
        con.sql(f"create or replace temp view raw_{tname} as "
                f"select * from read_parquet('{src}') {guard}")
        select = ", ".join(f"null::varchar as {f.name}" if f.name in PERSON_NAME_FIELDS
                           else f"{typed_expr(f)} as {f.name}" for f in silver_layout(rt))
        sql = f"select {select}, snapshot_date, _line_number, _extra_fields from raw_{tname}"
        if rt == "EN":  # an individual's name, or one that may be, is also filed as entity_name
            key = withhold.filer_key(f"raw_{tname}", f"'{tname}:' || raw_{tname}._line_number")
            sql = sql.replace(", snapshot_date, _line_number", f", {key} as _filer_key, snapshot_date, _line_number", 1)
            w = withhold.withheld("t.entity_type_code", "t._filer_key", "t.entity_name")
            blanked = ", ".join(
                f"case when {w} or coalesce({contact.holds_contact('t.' + c)}, false) then null else {c} end as {c}"
                if c != "entity_name" else f"case when {w} then null else {c} end as {c}"
                for c in WITHHELD_WITH_NAME)  # an attention line holding contact text is withheld too (#64)
            sql = (f"select * exclude (_filer_key, snapshot_date, _line_number, _extra_fields) replace ({blanked}), "
                   f"{w} as name_withheld, snapshot_date, _line_number, _extra_fields from ({sql}) t")
        if rt in ("CO", "DE"):
            sql = (f"select * exclude (snapshot_date, _line_number, _extra_fields), "
                   f"{_dms('latitude', 'S')} as latitude, {_dms('longitude', 'W')} as longitude, "
                   f"snapshot_date, _line_number, _extra_fields from ({sql})")
        typed = con.sql(f"{sql} order by _line_number").to_arrow_table()
        con.register(tname, typed)
        _write(typed, Path(silver_root) / tname / snap.isoformat() / "data.parquet")
        counts[tname] = typed.num_rows

        has_usi = any(f.name == "unique_system_identifier" for f in layout)
        usi = ("try_cast(nullif(trim(unique_system_identifier), '') as bigint)" if has_usi
               else "cast(null as bigint)")
        if rt in BRONZE_ONLY:
            rejects.append(f"""
                select '{tname}' as source_table, snapshot_date, _line_number,
                       {usi} as unique_system_identifier, '*' as column_name,
                       cast(_source_field_count as varchar) as raw_value,
                       'too many fields; record kept only in bronze' as reason
                from read_parquet('{src}')
                where _source_field_count > {len(layout)}
            """)
        for f in silver_layout(rt):
            if f.kind == "string":
                continue
            rejects.append(f"""
                select '{tname}' as source_table, snapshot_date, _line_number,
                       {usi} as unique_system_identifier,
                       '{f.name}' as column_name, {f.name} as raw_value,
                       'unparseable {f.kind}' as reason
                from raw_{tname}
                where nullif(trim({f.name}), '') is not null and ({typed_expr(f)}) is null
            """)
        if rt in ("CO", "DE"):
            usi_typed = "unique_system_identifier" if has_usi else "cast(null as bigint)"
            rejects.append(f"""
                select '{tname}', snapshot_date, _line_number, {usi_typed}, 'latitude/longitude',
                       concat_ws(',', cast(latitude as varchar), cast(longitude as varchar)),
                       'coordinate out of range'
                from {tname}
                where latitude not between -90 and 90 or longitude not between -180 and 180
            """)
    rej = con.sql(" union all ".join(rejects) + " order by 1, 3, 5").to_arrow_table() if rejects else None
    if rej is not None:
        _write(rej, Path(silver_root) / "rejects" / snap.isoformat() / "data.parquet")
        counts["rejects"] = rej.num_rows
    return counts


def build_registration(con: duckdb.DuckDBPyConnection, silver_root: Path, snap: date) -> pa.Table:
    """One current registration per registration number, with one representative point.

    Point choice: the tower coordinate (type ``T``) if present, otherwise the
    array position with the lowest number; ties go to the earliest line.
    """
    reg = con.sql("""
        with ra as (
            select * from reg_ra
            where registration_number is not null and coalesce(archive_flag_code, 'C') = 'C'
            qualify row_number() over (partition by registration_number
                                       order by version desc nulls last, _line_number) = 1
        ),
        pt as (
            select unique_system_identifier, coordinate_type, latitude, longitude,
                   array_tower_position, array_total_tower
            from reg_co
            where latitude between -90 and 90 and longitude between -180 and 180
            qualify row_number() over (
                partition by unique_system_identifier
                order by (coordinate_type = 'T') desc, array_tower_position nulls last, _line_number) = 1
        )
        select ra.* exclude (_line_number, _extra_fields),
               pt.coordinate_type, pt.latitude, pt.longitude, pt.array_total_tower,
               ra._line_number
        from ra left join pt using (unique_system_identifier)
        order by registration_number
    """).to_arrow_table()
    con.register("registration", reg)
    _write(reg, Path(silver_root) / "registration" / snap.isoformat() / "data.parquet")
    return reg


def owner_name_withheld(alias: str) -> str:
    """True where the owner's name is withheld before the published-filer exception: entity
    type Individual or not given, or a name that contains an email address, a phone number
    or a PO box (#64, contact.py). Silver applies the exception (withhold.withheld)."""
    return (f"({withhold.type_withheld(f'{alias}.entity_type_code')} "
            f"or {contact.holds_contact(f'{alias}.entity_name')})")


def _owner_cols(alias: str) -> str:
    withheld = f"{alias}.name_withheld"  # set per EN record in build_typed
    return ", ".join(f"case when {withheld} then null else {alias}.{c} end as {c}" if c in OWNER_NAME_FIELDS
                     else f"{alias}.{c}" for c in OWNER.tracked)


def owner_snapshot(con) -> pa.Table:
    cols = _owner_cols("en")
    return con.sql(f"""
        select r.registration_number, {cols}, r.unique_system_identifier
        from registration r join reg_en en using (unique_system_identifier)
        where en.entity_type = 'O'
        qualify row_number() over (partition by r.registration_number order by en._line_number) = 1
    """).to_arrow_table()


def status_snapshot(con) -> pa.Table:
    cols = ", ".join(STATUS.key + STATUS.attr_cols())
    return con.sql(f"select {cols} from registration").to_arrow_table()


def owner_events_from_applications(con) -> pa.Table:
    """Owner per effective application, dated by its action date. Unverified against real files."""
    cols = _owner_cols("en")
    bad = ", ".join(f"'{s}'" for s in INEFFECTIVE_APPLICATION_STATUS)
    return con.sql(f"""
        select ra.registration_number, {cols}, ra.unique_system_identifier,
               coalesce(ra.date_action, ra.date_issued, ra.date_received) as event_date,
               ra._line_number as event_order
        from app_ra ra join app_en en using (unique_system_identifier)
        where en.entity_type = 'O' and ra.registration_number is not null
          and coalesce(ra.status_code, '') not in ({bad})
        qualify row_number() over (partition by ra.unique_system_identifier order by en._line_number) = 1
    """).to_arrow_table()


def history_path(silver_root: Path, spec: scd2.SCD2Spec) -> Path:
    return Path(silver_root) / f"{spec.name}_history_scd2.parquet"


def _read_history(path: Path) -> pa.Table | None:
    return pq.read_table(path) if path.exists() else None


def build_silver(bronze_root: Path, silver_root: Path, snap: date, backfill: bool = True) -> dict:
    con = duckdb.connect()
    memtrace.apply_limit(con)
    report = build_typed(con, bronze_root, silver_root, snap)
    if "reg_ra" not in report:
        raise FileNotFoundError(f"no registrations (reg_ra) in bronze for {snap}")
    reg = build_registration(con, silver_root, snap)
    report["registration"] = reg.num_rows

    for spec, snapshot in ((OWNER, owner_snapshot(con)), (STATUS, status_snapshot(con))):
        path = history_path(silver_root, spec)
        history = scd2.merge(spec, _read_history(path), snapshot, snap)
        if spec is OWNER and backfill:
            events = owner_events_from_applications(con) if {"app_ra", "app_en"} <= report.keys() else None
            if events is not None and events.num_rows:
                history = scd2.seed_from_events(spec, history, events, BACKFILL_SOURCE, "event_order")
        _write(history, path)
        report[f"{spec.name}_history_rows"] = history.num_rows
    return report
