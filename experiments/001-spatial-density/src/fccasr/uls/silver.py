"""ULS silver: typed licence tables, the structure link fields, and SCD2 histories.

Per snapshot (``<silver_root>/<table>/<snapshot_date>/data.parquet``):

* one typed table per record type (``uls_hd`` ... ``uls_em``), all families
  together with a ``source_family`` column. Blanks become nulls, numbers and
  dates are parsed. ``uls_lo`` gains signed decimal ``latitude`` and
  ``longitude`` and ``asr_registration_number``, the cited ASR number in the
  seven-digit form ASR uses, so it joins to ``dim_structure``;
* ``uls_rejects``: every value that failed to parse or a range check.

Cumulative (``<silver_root>/uls_<name>_history_scd2.parquet``): licence,
location, antenna, frequency and path as SCD Type 2, see :mod:`fccasr.scd2`.

Privacy. Silver and gold are meant to be published, so silver leaves out:
licensees' and contacts' addresses, phone numbers and email addresses, personal
name parts, contact entities altogether (entity types starting ``C``), the
entity name and attention line of any licensee whose applicant type is ``I``
(individual) or not given, unless the same filer also files under a business
type (:mod:`fccasr.withhold`), the
certifier's name and title, the voluntary demographic answers (sex, race,
ethnicity) and the licensee qualification answers (alien ownership,
revocations, convictions, adjudications) on the licence header. All of it
stays in private bronze.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb

from .. import contact, duck, memtrace, scd2, withhold
from ..schema import Field
from ..silver import typed_expr
from .layouts import LAYOUTS, RECORDS, table_name

BRONZE_ONLY = {
    "HD": ("alien", "alien_government", "alien_corporation", "alien_officer", "alien_control",
           "revoked", "convicted", "adjudged",
           "certifier_first_name", "certifier_mi", "certifier_last_name", "certifier_suffix", "certifier_title",
           "sex", "african_american", "native_american", "hawaiian", "asian", "white", "ethnicity"),
    "EN": ("first_name", "mi", "last_name", "suffix", "phone", "fax", "email", "street_address",
           "zip_code", "po_box"),
}
# Withheld together with the licensee's name; published where the name is (DHK, 2026-12-06).
WITHHELD_WITH_NAME = ("entity_name", "attention_line")
# A licensee entity type in ULS: L licensee; contacts start with C (CL, CE, CR, CS).
CONTACT_ENTITY_PREFIX = "C"
INDIVIDUAL_APPLICANT = "I"


def licensee_name_withheld(col: str = "applicant_type_code", name: str = "entity_name") -> str:
    """True where a licensee's name is withheld before the published-filer exception:
    applicant type Individual or not given, or a name that contains an email address, a
    phone number or a PO box.

    Same rule as ASR owners (silver.owner_name_withheld). Type rule decided by DHK on
    2026-12-06, contact rule on 2026-12-07 (#64, contact.py). A type-withheld name is still
    published when the same filer also files under a business type (``publish_licensee_keys``).
    """
    return (f"({withhold.type_withheld(col)} "
            f"or {contact.holds_contact(name)})")


def publish_licensee_keys(con: duckdb.DuckDBPyConnection, bronze_root: Path, snap: date) -> None:
    """Licensees whose name is published although their applicant type is Individual or missing.

    ULS has no holdings rule: only a filer that also files as a business (same FRN, or
    same normalized name without one) in this snapshot. Registers ``published_filer_keys``.
    """
    src_dir = _bronze_glob(bronze_root, "EN", snap)
    if not any(src_dir.glob("*.parquet")):
        withhold.empty_published(con)
        return
    key = withhold.filer_key("en", "'uls_en:' || en._source_family || ':' || en._line_number")
    con.sql(f"""
        create or replace temp table published_filer_keys as
        select distinct {key} as filer_key, '{withhold.REASON_BUSINESS_TYPE}' as reason
        from read_parquet('{src_dir}/*.parquet', union_by_name = true) en
        where trim(en.entity_type) = 'L' and en._source_field_count <= {len(LAYOUTS["EN"])}
          and not {withhold.type_withheld('en.applicant_type_code')}
    """)

LICENCE = scd2.SCD2Spec(
    name="uls_licence",
    key=("unique_system_identifier",),
    tracked=("call_sign", "license_status", "radio_service_code", "grant_date", "expired_date",
             "cancellation_date", "licensee_name", "licensee_frn", "licensee_applicant_type_code",
             "licensee_name_withheld"),
    carried=("source_family", "effective_date", "last_action_date"),
)
LOCATION = scd2.SCD2Spec(
    name="uls_location",
    key=("unique_system_identifier", "location_number"),
    tracked=("location_type_code", "latitude", "longitude", "asr_registration_number", "ground_elevation",
             "height_of_support_structure", "overall_height_of_structure", "structure_type",
             "location_state", "location_county"),
    carried=("call_sign",),
)
ANTENNA = scd2.SCD2Spec(
    name="uls_antenna",
    key=("unique_system_identifier", "location_number", "antenna_number"),
    tracked=("antenna_type_code", "azimuth", "beamwidth", "gain", "tilt", "height_to_tip",
             "height_to_center_raat", "polarization_code", "maximum_erp", "path_number"),
    carried=("call_sign",),
)
# One antenna can list the same frequency more than once, as separate records told apart
# by freq_seq_id (498,079 such keys, 2,815,118 rows, in the 2026-11-29 files), so the
# sequence number is part of the key. It can be blank, so a missing one doesn't drop the row.
FREQUENCY = scd2.SCD2Spec(
    name="uls_frequency",
    key=("unique_system_identifier", "location_number", "antenna_number", "frequency_assigned", "freq_seq_id"),
    nullable_key=("freq_seq_id",),
    tracked=("frequency_upper_band", "class_station_code", "power_output", "power_erp", "eirp"),
    carried=("call_sign",),
)
PATH = scd2.SCD2Spec(
    name="uls_path",
    key=("unique_system_identifier", "path_number"),
    tracked=("transmit_location_number", "transmit_antenna_number", "receiver_location_number",
             "receiver_antenna_number", "receiver_callsign", "path_type_desc"),
    carried=("callsign",),
)
SPECS = (LICENCE, LOCATION, ANTENNA, FREQUENCY, PATH)


def silver_layout(record_type: str) -> tuple[Field, ...]:
    drop = set(BRONZE_ONLY.get(record_type, ()))
    return tuple(f for f in LAYOUTS[record_type] if f.name not in drop)


def _dms(p: str, negative: str) -> str:
    return (f"(case when {p}_direction = '{negative}' then -1 else 1 end) * "
            f"({p}_degrees + coalesce({p}_minutes, 0) / 60.0 + coalesce({p}_seconds, 0) / 3600.0)")


# The FCC's seven-digit ASR number: strip anything that is not a digit and leading
# zeros, then pad back to seven. Anything longer than seven digits is not an ASR number.
ASR_NUMBER = """
    case when length(ltrim(regexp_replace(coalesce(tower_registration_number, ''), '[^0-9]', '', 'g'), '0'))
              between 1 and 7
         then lpad(ltrim(regexp_replace(tower_registration_number, '[^0-9]', '', 'g'), '0'), 7, '0')
    end
"""


# What some filers put in tower_registration_number when the site has no ASR number:
# "N/A", "NA", "n/a" and the like. Silver stores it as null and logs no reject, since
# it says the same thing as a blank. Real malformed numbers are still rejected.
NOT_APPLICABLE = "upper(regexp_replace(trim({col}), '[[:space:]./-]', '', 'g')) = 'NA'"


# Whether a filed location is usable (issue #61). A latitude outside -90 to 90 or a
# longitude outside -180 to 180, or one that is not a finite number, is not a
# location. Silver keeps the value as filed and logs it in uls_rejects; gold nulls
# it and everything computed from it. Nothing is guessed (sign flips, swapped
# columns), because no fix can be checked against the source.
COORDINATE_STATUSES = ("valid", "invalid_source", "missing")


def coordinate_status_sql(lat: str = "latitude", lon: str = "longitude") -> str:
    """``valid``, ``invalid_source`` (a filed value out of range or not finite) or ``missing``."""
    def bad(col: str, limit: int) -> str:
        return (f"({col} is not null and not (isfinite(cast({col} as double)) "
                f"and cast({col} as double) between -{limit} and {limit}))")
    return (f"case when {bad(lat, 90)} or {bad(lon, 180)} then 'invalid_source' "
            f"when {lat} is null or {lon} is null then 'missing' else 'valid' end")


def history_path(silver_root: Path, spec: scd2.SCD2Spec) -> Path:
    return Path(silver_root) / f"{spec.name}_history_scd2.parquet"


def _bronze_glob(bronze_root: Path, rt: str, snap: date) -> Path:
    return Path(bronze_root) / table_name(rt) / snap.isoformat()


def build_typed(con: duckdb.DuckDBPyConnection, bronze_root: Path, silver_root: Path, snap: date) -> dict:
    counts, rejects = {}, []
    publish_licensee_keys(con, bronze_root, snap)
    for rt in RECORDS:
        tname = table_name(rt)
        src_dir = _bronze_glob(bronze_root, rt, snap)
        if not any(src_dir.glob("*.parquet")):
            continue
        layout = LAYOUTS[rt]
        src = f"read_parquet('{src_dir}/*.parquet', union_by_name = true)"
        # Too many fields means a stray separator shifted the values; where contact
        # details exist, a phone or email could land in a published column.
        guard = f"where _source_field_count <= {len(layout)}" if rt in BRONZE_ONLY else ""
        con.sql(f"create or replace temp view raw_{tname} as select * from {src} {guard}")
        select = ", ".join(f"{typed_expr(f)} as {f.name}" for f in silver_layout(rt))
        sql = (f"select {select}, _source_family as source_family, snapshot_date, _line_number, "
               f"_extra_fields from raw_{tname}")
        if rt == "LO":
            na = NOT_APPLICABLE.format(col="tower_registration_number")
            sql = (f"select * exclude (source_family, snapshot_date, _line_number, _extra_fields) "
                   f"replace (case when {na} then null else tower_registration_number end "
                   f"as tower_registration_number), "
                   f"{_dms('lat', 'S')} as latitude, {_dms('long', 'W')} as longitude, "
                   f"{ASR_NUMBER} as asr_registration_number, "
                   f"source_family, snapshot_date, _line_number, _extra_fields from ({sql})")
        if rt == "EN":
            key = withhold.filer_key(f"raw_{tname}", f"'uls_en:' || raw_{tname}._source_family "
                                                     f"|| ':' || raw_{tname}._line_number")
            sql = sql.replace(", _source_family as source_family", f", {key} as _filer_key, "
                              "_source_family as source_family", 1)
            w = withhold.withheld("t.applicant_type_code", "t._filer_key", "t.entity_name")
            blanked = ", ".join(
                f"case when {w} or coalesce({contact.holds_contact('t.' + c)}, false) then null else {c} end as {c}"
                if c != "entity_name" else f"case when {w} then null else {c} end as {c}"
                for c in WITHHELD_WITH_NAME)  # an attention line holding contact text is withheld too (#64)
            sql = (f"select * exclude (_filer_key, source_family, snapshot_date, _line_number, _extra_fields) "
                   f"replace ({blanked}), {w} as name_withheld, "
                   f"source_family, snapshot_date, _line_number, _extra_fields from ({sql}) t "
                   f"where coalesce(entity_type, '') not like '{CONTACT_ENTITY_PREFIX}%'")
        out = Path(silver_root) / tname / snap.isoformat() / "data.parquet"
        with memtrace.step(f"typed:{tname}", con, Path(silver_root).parent / ".duckdb_tmp"):
            counts[tname] = duck.copy_to(con, f"{sql} order by source_family, _line_number", out)
        con.sql(f"create or replace view {tname} as select * from read_parquet('{out}')")

        usi = "try_cast(nullif(trim(unique_system_identifier), '') as bigint)"
        if rt in BRONZE_ONLY:
            rejects.append(f"""
                select '{tname}' as source_table, snapshot_date, _source_family as source_family,
                       _line_number, {usi} as unique_system_identifier, '*' as column_name,
                       cast(_source_field_count as varchar) as raw_value,
                       'too many fields; record kept only in bronze' as reason
                from {src} where _source_field_count > {len(layout)}
            """)
        for f in silver_layout(rt):
            if f.kind == "string":
                continue
            rejects.append(f"""
                select '{tname}', snapshot_date, _source_family, _line_number, {usi},
                       '{f.name}', {f.name}, 'unparseable {f.kind}'
                from raw_{tname}
                where nullif(trim({f.name}), '') is not null and ({typed_expr(f)}) is null
            """)
        if rt == "LO":
            rejects.append(f"""
                select '{tname}', snapshot_date, source_family, _line_number, unique_system_identifier,
                       'latitude/longitude',
                       concat_ws(',', cast(latitude as varchar), cast(longitude as varchar)),
                       'coordinate out of range'
                from {tname} where {coordinate_status_sql()} = 'invalid_source'
                union all
                select '{tname}', snapshot_date, source_family, _line_number, unique_system_identifier,
                       'tower_registration_number', tower_registration_number, 'not a seven-digit ASR number'
                from {tname}
                where nullif(trim(tower_registration_number), '') is not null and asr_registration_number is null
            """)
        if rt == "AN":
            rejects.append(f"""
                select '{tname}', snapshot_date, source_family, _line_number, unique_system_identifier,
                       'azimuth', cast(azimuth as varchar), 'azimuth outside 0 to 360'
                from {tname} where azimuth not between 0 and 360
                union all
                select '{tname}', snapshot_date, source_family, _line_number, unique_system_identifier,
                       'beamwidth', cast(beamwidth as varchar), 'beamwidth outside 0 to 360'
                from {tname} where beamwidth <= 0 or beamwidth > 360
            """)
    if rejects:
        counts["uls_rejects"] = duck.copy_to(con, " union all ".join(rejects) + " order by 1, 3, 4, 6",
                                             Path(silver_root) / "uls_rejects" / snap.isoformat() / "data.parquet")
    return counts


def _dedup(con, table: str, key: tuple[str, ...], select: str, report: dict, label: str,
           nullable: tuple[str, ...] = ()) -> str:
    """One row per key, as a view; returns its name. Duplicates should not exist in a complete file;
    count and keep the first. Rows missing a key column are left out, except the ``nullable`` ones."""
    k = ", ".join(key)
    present = " and ".join(f"{c} is not null" for c in key if c not in nullable)
    report[f"{label}_duplicate_keys"] = con.sql(
        f"select count(*) from (select {k} from {table} where {present}"
        f" group by all having count(*) > 1)").fetchall()[0][0]
    con.sql(f"""
        create or replace temp view snap_{label} as
        select {select} from {table}
        where {present}
        qualify row_number() over (partition by {k} order by source_family, _line_number) = 1
    """)
    return f"snap_{label}"


def snapshots(con, report: dict) -> dict[str, str]:
    out = {}
    con.sql("""
        create or replace temp view licensee as
        select unique_system_identifier, entity_name as licensee_name, frn as licensee_frn,
               applicant_type_code as licensee_applicant_type_code, name_withheld as licensee_name_withheld
        from uls_en where entity_type = 'L'
        qualify row_number() over (partition by unique_system_identifier order by _line_number) = 1
    """)
    con.sql("""
        create or replace temp view hd_l as
        select h.*, l.licensee_name, l.licensee_frn, l.licensee_applicant_type_code, l.licensee_name_withheld
        from uls_hd h left join licensee l using (unique_system_identifier)
    """)
    out[LICENCE.name] = _dedup(con, "hd_l", LICENCE.key, ", ".join(LICENCE.key + LICENCE.attr_cols()),
                               report, LICENCE.name)
    for spec, table in ((LOCATION, "uls_lo"), (ANTENNA, "uls_an"), (FREQUENCY, "uls_fr"), (PATH, "uls_pa")):
        out[spec.name] = _dedup(con, table, spec.key, ", ".join(spec.key + spec.attr_cols()), report, spec.name,
                                spec.nullable_key)
    return out


def build_silver(bronze_root: Path, silver_root: Path, snap: date) -> dict:
    con = duck.connect(Path(silver_root).parent / ".duckdb_tmp")  # beside silver, so it never ships with it
    report = build_typed(con, bronze_root, silver_root, snap)
    if "uls_hd" not in report:
        raise FileNotFoundError(f"no licence headers (uls_hd) in ULS bronze for {snap}")
    for rt in ("EN", "LO", "AN", "FR", "PA"):  # an absent family member still needs an empty table
        t = table_name(rt)
        if t not in report:
            names = [f.name for f in silver_layout(rt)]
            con.sql(f"create or replace temp view {t} as select "
                    + ", ".join(f"cast(null as varchar) as {n}" for n in names)
                    + ", null as source_family, null as _line_number where false")
    # The five histories move to a snapshot together: each new file is staged and all are
    # swapped in only after every one was written, so a failure leaves all five as they were.
    staged: list = []
    try:
        for name, snapshot in snapshots(con, report).items():
            spec = next(s for s in SPECS if s.name == name)
            with memtrace.step(f"history:{name}", con, Path(silver_root).parent / ".duckdb_tmp"):
                report[f"{name}_history_rows"] = scd2.merge_file(con, spec, snapshot,
                                                                 history_path(silver_root, spec), snap, staged=staged)
        with memtrace.step("history:commit"):
            scd2.commit(staged)  # undoes its own swaps and removes the staged files if one fails
    except BaseException:
        scd2.discard(staged)
        raise
    return report
