"""Gold: a star schema over every snapshot in silver. Rebuilt in full on each run.

Facts
    fact_registration_snapshot  one row per registration per snapshot date
    fact_registration_change    one row per change between consecutive snapshots (the weekly
                                delta): insert, delete, relocate, status_change, owner_change,
                                height_change

Dimensions (denormalised: code descriptions are folded in, no snowflake)
    dim_structure   current structure attributes (SCD1)
    dim_owner       ownership history (SCD2). Contact details never reach silver;
                    individuals' first and last names are also left out here,
                    beyond the entity name
    dim_status      status history (SCD2)
    dim_date        calendar
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from . import memtrace
from .schema import COORDINATE_TYPES, ENTITY_TYPES, STATUS_CODES
from .silver import OWNER, STATUS, _write, history_path

GOLD_TABLES = ("dim_date", "dim_structure", "dim_owner", "dim_status",
               "fact_registration_snapshot", "fact_registration_change")
# Coordinates closer than this (degrees, ~1 cm) are the same point.
RELOCATE_EPSILON = 1e-7

# The FCC's public page for one registration, keyed by its Unique System Identifier
# (regKey is that number, not the registration number). Anyone can follow it to the
# full record, owner's name included, which dim_owner withholds for individuals.
ASR_RECORD_URL = "https://wireless2.fcc.gov/UlsApp/AsrSearch/asrRegistration.jsp?regKey="


def _codes(con, name: str, mapping: dict) -> None:
    con.sql(f"create or replace temp table {name} (code varchar, description varchar)")
    con.executemany(f"insert into {name} values (?, ?)", list(mapping.items()))


def build_gold(silver_root: Path, gold_root: Path) -> dict:
    silver_root, gold_root = Path(silver_root), Path(gold_root)
    con = duckdb.connect()
    memtrace.apply_limit(con)
    con.sql(f"create view registration as select * from read_parquet('{silver_root}/registration/*/data.parquet')")
    con.register("owner_h", pq.read_table(history_path(silver_root, OWNER)))
    con.register("status_h", pq.read_table(history_path(silver_root, STATUS)))
    _codes(con, "status_codes", STATUS_CODES)
    _codes(con, "entity_types", ENTITY_TYPES)
    _codes(con, "coordinate_types", COORDINATE_TYPES)

    con.sql("""
        create temp table dim_owner as
        select h.owner_sk, h.registration_number, h.unique_system_identifier,
               h.entity_name, h.name_withheld, h.entity_type_code, et.description as entity_type,
               h.entity_type_other, h.frn, h.city, h.state,
               h.valid_from, h.valid_to, h.is_current, h.history_source
        from owner_h h left join entity_types et on et.code = h.entity_type_code
        order by registration_number, valid_from
    """)
    con.sql("""
        create temp table dim_status as
        select h.status_sk, h.registration_number, h.unique_system_identifier,
               h.status_code, sc.description as status,
               h.date_constructed, h.date_dismantled, h.date_action, h.date_issued,
               h.application_purpose,
               h.valid_from, h.valid_to, h.is_current, h.history_source
        from status_h h left join status_codes sc on sc.code = h.status_code
        order by registration_number, valid_from
    """)
    con.sql(f"""
        create temp table dim_structure as
        select md5('structure' || registration_number) as structure_sk,
               registration_number, unique_system_identifier,
               '{ASR_RECORD_URL}' || unique_system_identifier::varchar as asr_record_url, structure_type,
               structure_street_address, structure_city, structure_state_code, county_code, zip_code,
               height_of_structure, ground_elevation, overall_height_above_ground, overall_height_amsl,
               faa_study_number, faa_circular_number, date_faa_determination_issued,
               specification_option, painting_and_lighting, mark_light_code, mark_light_other,
               faa_emi_flag, nepa_flag, date_entered, date_received,
               coordinate_type, ct.description as coordinate_type_description, array_total_tower,
               snapshot_date as last_seen_snapshot_date
        from registration r left join coordinate_types ct on ct.code = r.coordinate_type
        qualify row_number() over (partition by registration_number order by snapshot_date desc) = 1
        order by registration_number
    """)
    con.sql("""
        create temp table fact_registration_snapshot as
        select r.snapshot_date,
               cast(strftime(r.snapshot_date, '%Y%m%d') as integer) as snapshot_date_key,
               r.registration_number, r.unique_system_identifier,
               md5('structure' || r.registration_number) as structure_sk,
               o.owner_sk, s.status_sk, s.status_code,
               r.coordinate_type, r.latitude, r.longitude,
               r.height_of_structure, r.ground_elevation,
               r.overall_height_above_ground, r.overall_height_amsl
        from registration r
        left join owner_h o on o.registration_number = r.registration_number
             and o.valid_from <= r.snapshot_date and r.snapshot_date < coalesce(o.valid_to, date '9999-12-31')
        left join status_h s on s.registration_number = r.registration_number
             and s.valid_from <= r.snapshot_date and r.snapshot_date < coalesce(s.valid_to, date '9999-12-31')
        order by snapshot_date, registration_number
    """)
    con.sql(f"""
        create temp table fact_registration_change as
        with snaps as (
            select snapshot_date, lag(snapshot_date) over (order by snapshot_date) as previous_snapshot_date
            from (select distinct snapshot_date from fact_registration_snapshot)
        ),
        prev as (
            select s.snapshot_date, s.previous_snapshot_date, p.registration_number,
                   p.latitude, p.longitude, p.status_code, p.owner_sk,
                   p.overall_height_above_ground, p.overall_height_amsl
            from snaps s join fact_registration_snapshot p on p.snapshot_date = s.previous_snapshot_date
        ),
        cur as (
            select s.snapshot_date, s.previous_snapshot_date, f.registration_number,
                   f.latitude, f.longitude, f.status_code, f.owner_sk,
                   f.overall_height_above_ground, f.overall_height_amsl
            from snaps s join fact_registration_snapshot f on f.snapshot_date = s.snapshot_date
            where s.previous_snapshot_date is not null
        ),
        joined as (
            select coalesce(c.snapshot_date, p.snapshot_date) as change_date,
                   coalesce(c.previous_snapshot_date, p.previous_snapshot_date) as previous_snapshot_date,
                   coalesce(c.registration_number, p.registration_number) as registration_number,
                   p.latitude as lat_before, p.longitude as lon_before,
                   c.latitude as lat_after, c.longitude as lon_after,
                   p.status_code as status_before, c.status_code as status_after,
                   p.owner_sk as owner_sk_before, c.owner_sk as owner_sk_after,
                   p.overall_height_above_ground as height_agl_before,
                   c.overall_height_above_ground as height_agl_after,
                   p.overall_height_amsl as height_amsl_before, c.overall_height_amsl as height_amsl_after,
                   p.registration_number is null as is_insert,
                   c.registration_number is null as is_delete
            from cur c full outer join prev p
                 on p.snapshot_date = c.snapshot_date and p.registration_number = c.registration_number
        ),
        typed as (
            select *, unnest([
                case when is_insert then 'insert' end,
                case when is_delete then 'delete' end,
                case when not is_insert and not is_delete and (
                    (lat_before is null) <> (lat_after is null)
                    or abs(lat_before - lat_after) > {RELOCATE_EPSILON}
                    or abs(lon_before - lon_after) > {RELOCATE_EPSILON}) then 'relocate' end,
                case when not is_insert and not is_delete
                     and status_before is distinct from status_after then 'status_change' end,
                case when not is_insert and not is_delete
                     and owner_sk_before is distinct from owner_sk_after then 'owner_change' end,
                case when not is_insert and not is_delete
                     and (height_agl_before is distinct from height_agl_after
                          or height_amsl_before is distinct from height_amsl_after) then 'height_change' end
            ]) as change_type
            from joined
        )
        select change_date, cast(strftime(change_date, '%Y%m%d') as integer) as change_date_key,
               previous_snapshot_date, registration_number, change_type,
               lat_before, lon_before, lat_after, lon_after,
               status_before, status_after, owner_sk_before, owner_sk_after,
               height_agl_before, height_agl_after, height_amsl_before, height_amsl_after
        from typed where change_type is not null
        order by change_date, registration_number, change_type
    """)
    con.sql("""
        create temp table dim_date as
        with bounds as (
            select least(min(snapshot_date), (select min(valid_from) from owner_h),
                         (select min(valid_from) from status_h)) as lo,
                   max(snapshot_date) as hi
            from fact_registration_snapshot
        )
        select cast(strftime(d, '%Y%m%d') as integer) as date_key, cast(d as date) as date,
               year(d) as year, quarter(d) as quarter, month(d) as month, day(d) as day,
               isodow(d) as iso_day_of_week, cast(strftime(d, '%G-W%V') as varchar) as iso_week
        from bounds, range(cast(lo as timestamp), cast(hi as timestamp) + interval 1 day, interval 1 day) t(d)
        order by d
    """)

    report = {}
    for t in GOLD_TABLES:
        tbl: pa.Table = con.sql(f"select * from {t}").to_arrow_table()
        _write(tbl, gold_root / f"{t}.parquet")
        report[t] = tbl.num_rows
    return report
