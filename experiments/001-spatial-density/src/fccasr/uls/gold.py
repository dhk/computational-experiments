"""ULS gold: licences, the structure link, antenna and microwave path facts.

Rebuilt from every silver snapshot each time, like the ASR gold layer, and
written to ``<data>/uls/gold/uls_<table>.parquet``. The structure link reads
the ASR gold tables (``<data>/gold``) when they exist:

* ``uls_dim_licence``: the licence SCD2 history (call sign, service, status,
  dates, and the licensee's name for organisations only).
* ``uls_bridge_structure_location``: each ULS location in each snapshot with
  the ASR structure it cites, if that registration exists, and the evidence:
  distance between the two sets of coordinates and ``match_quality``.
* ``uls_fact_antenna_snapshot``: one row per antenna per snapshot, keyed to
  licence, location and structure, with pointing (azimuth, beamwidth, tilt),
  gain, height, and its frequency range and power from the frequency records.
* ``uls_fact_microwave_path``: one row per path per snapshot with both
  endpoints, their structure keys, length and bearing.

Nothing here models coverage. Azimuth and beamwidth say which way an antenna
points and how wide its main lobe is, as filed; they do not say how far a
signal reaches.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from ..silver import _write
from .silver import ANTENNA, LICENCE, LOCATION, PATH, history_path

GOLD_TABLES = ("uls_dim_licence", "uls_bridge_structure_location", "uls_fact_antenna_snapshot",
               "uls_fact_microwave_path")
# Which family a licence came from is the one service grouping the FCC files give
# directly: each complete zip holds a defined set of radio services.
SERVICE_GROUPS = {"micro": "Microwave", "cell": "Cellular (site-based)", "lmpriv": "Private land mobile",
                  "lmcomm": "Commercial land mobile", "paging": "Paging"}
# Distance between the ULS and ASR coordinates of a location that cites an ASR
# number. ULS coordinates are filed to a tenth of a second (about 3 m); older
# filings in a different datum can sit tens of metres off.
CONFIRMED_M = 150
NEAR_M = 2000
EARTH_RADIUS_M = 6371008.8


def _haversine(lat1, lon1, lat2, lon2) -> str:
    return f"""({EARTH_RADIUS_M} * 2 * asin(sqrt(
        pow(sin(radians({lat2} - {lat1}) / 2), 2) +
        cos(radians({lat1})) * cos(radians({lat2})) * pow(sin(radians({lon2} - {lon1}) / 2), 2))))"""


def _bearing(lat1, lon1, lat2, lon2) -> str:
    return f"""((degrees(atan2(
        sin(radians({lon2} - {lon1})) * cos(radians({lat2})),
        cos(radians({lat1})) * sin(radians({lat2})) -
        sin(radians({lat1})) * cos(radians({lat2})) * cos(radians({lon2} - {lon1})))) + 360) % 360)"""


def _as_of(alias: str, key_on: str, snap: str = "s.snapshot_date") -> str:
    return (f"{key_on} and {alias}.valid_from <= {snap} "
            f"and {snap} < coalesce({alias}.valid_to, date '9999-12-31')")


def build_gold(silver_root: Path, gold_root: Path, asr_gold_root: Path | None = None) -> dict:
    silver_root, gold_root = Path(silver_root), Path(gold_root)
    asr_gold_root = Path(asr_gold_root) if asr_gold_root else gold_root
    con = duckdb.connect()
    for t in ("uls_hd", "uls_lo", "uls_an", "uls_fr", "uls_pa"):
        con.sql(f"create view {t} as select * from read_parquet('{silver_root}/{t}/*/data.parquet', "
                f"union_by_name = true)")
    for spec in (LICENCE, LOCATION, ANTENNA, PATH):
        con.register(spec.name + "_h", pq.read_table(history_path(silver_root, spec)))
    con.sql("create temp table service_groups (source_family varchar, service_group varchar)")
    con.executemany("insert into service_groups values (?, ?)", list(SERVICE_GROUPS.items()))

    asr_fact = asr_gold_root / "fact_registration_snapshot.parquet"
    asr_dim = asr_gold_root / "dim_structure.parquet"
    has_asr = asr_fact.exists() and asr_dim.exists()
    if has_asr:
        con.sql(f"create view asr as select registration_number, structure_sk, snapshot_date, latitude, longitude "
                f"from read_parquet('{asr_fact}') where latitude is not null")
        con.sql(f"create view asr_dim as select registration_number, structure_sk from read_parquet('{asr_dim}')")
    else:
        con.sql("create view asr as select null::varchar as registration_number, null::varchar as structure_sk, "
                "null::date as snapshot_date, null::double as latitude, null::double as longitude where false")
        con.sql("create view asr_dim as select null::varchar as registration_number, "
                "null::varchar as structure_sk where false")

    con.sql("""
        create temp table uls_dim_licence as
        select h.uls_licence_sk as licence_sk, h.unique_system_identifier, h.call_sign,
               h.source_family, g.service_group, h.radio_service_code, h.license_status,
               h.grant_date, h.expired_date, h.cancellation_date, h.effective_date, h.last_action_date,
               h.licensee_name, h.licensee_frn, h.licensee_applicant_type_code,
               h.valid_from, h.valid_to, h.is_current
        from uls_licence_h h left join service_groups g using (source_family)
        order by unique_system_identifier, valid_from
    """)
    con.sql(f"""
        create temp table uls_bridge_structure_location as
        with lo as (
            select snapshot_date, unique_system_identifier, location_number, call_sign, source_family,
                   asr_registration_number, latitude, longitude
            from uls_lo
            where unique_system_identifier is not null and location_number is not null
            qualify row_number() over (partition by snapshot_date, unique_system_identifier, location_number
                                       order by source_family, _line_number) = 1
        ),
        -- ASR position nearest in time: the latest ASR snapshot on or before the
        -- ULS snapshot, else the earliest after it.
        pos as (
            select lo.snapshot_date, lo.unique_system_identifier, lo.location_number,
                   a.latitude as asr_latitude, a.longitude as asr_longitude
            from lo join asr a on a.registration_number = lo.asr_registration_number
            qualify row_number() over (
                partition by lo.snapshot_date, lo.unique_system_identifier, lo.location_number
                order by (a.snapshot_date <= lo.snapshot_date) desc,
                         abs(date_diff('day', a.snapshot_date, lo.snapshot_date))) = 1
        )
        select lo.snapshot_date, cast(strftime(lo.snapshot_date, '%Y%m%d') as integer) as snapshot_date_key,
               lo.unique_system_identifier, lo.location_number, lo.call_sign, lo.source_family,
               lo.asr_registration_number, d.structure_sk,
               lo.latitude, lo.longitude, pos.asr_latitude, pos.asr_longitude,
               round({_haversine('lo.latitude', 'lo.longitude', 'pos.asr_latitude', 'pos.asr_longitude')}, 1)
                   as distance_m,
               case when lo.asr_registration_number is null then 'no_asr_number'
                    when {'false' if has_asr else 'true'} then 'asr_not_built'
                    when d.structure_sk is null then 'asr_number_not_found'
                    when lo.latitude is null or pos.asr_latitude is null then 'no_coordinates'
                    when {_haversine('lo.latitude', 'lo.longitude', 'pos.asr_latitude', 'pos.asr_longitude')}
                         <= {CONFIRMED_M} then 'confirmed'
                    when {_haversine('lo.latitude', 'lo.longitude', 'pos.asr_latitude', 'pos.asr_longitude')}
                         <= {NEAR_M} then 'near'
                    else 'distant' end as match_quality
        from lo
        left join asr_dim d on d.registration_number = lo.asr_registration_number
        left join pos using (snapshot_date, unique_system_identifier, location_number)
        order by snapshot_date, unique_system_identifier, location_number
    """)
    con.sql(f"""
        create temp table uls_fact_antenna_snapshot as
        with s as (
            select * from uls_an
            where unique_system_identifier is not null and location_number is not null
              and antenna_number is not null
            qualify row_number() over (
                partition by snapshot_date, unique_system_identifier, location_number, antenna_number
                order by source_family, _line_number) = 1
        ),
        fr as (
            select snapshot_date, unique_system_identifier, location_number, antenna_number,
                   min(frequency_assigned) as frequency_min_mhz,
                   max(coalesce(frequency_upper_band, frequency_assigned)) as frequency_max_mhz,
                   count(*) as frequency_count, max(power_erp) as max_power_erp_w, max(eirp) as max_eirp_dbm
            from uls_fr group by all
        )
        select s.snapshot_date, cast(strftime(s.snapshot_date, '%Y%m%d') as integer) as snapshot_date_key,
               s.unique_system_identifier, s.call_sign, l.licence_sk, l.service_group, l.radio_service_code,
               l.license_status, s.location_number, s.antenna_number, a.uls_antenna_sk as antenna_sk,
               b.structure_sk, b.asr_registration_number, b.match_quality, b.latitude, b.longitude,
               s.antenna_type_code, s.azimuth, s.beamwidth, s.tilt, s.gain, s.height_to_tip,
               s.height_to_center_raat, s.polarization_code, s.path_number,
               fr.frequency_min_mhz, fr.frequency_max_mhz, coalesce(fr.frequency_count, 0) as frequency_count,
               greatest(s.maximum_erp, fr.max_power_erp_w) as max_erp_w, fr.max_eirp_dbm
        from s
        left join uls_dim_licence l on {_as_of('l', 'l.unique_system_identifier = s.unique_system_identifier')}
        left join uls_antenna_h a on {_as_of('a', '''a.unique_system_identifier = s.unique_system_identifier
             and a.location_number = s.location_number and a.antenna_number = s.antenna_number''')}
        left join uls_bridge_structure_location b on b.snapshot_date = s.snapshot_date
             and b.unique_system_identifier = s.unique_system_identifier and b.location_number = s.location_number
        left join fr on fr.snapshot_date = s.snapshot_date
             and fr.unique_system_identifier = s.unique_system_identifier
             and fr.location_number = s.location_number and fr.antenna_number = s.antenna_number
        order by s.snapshot_date, s.unique_system_identifier, s.location_number, s.antenna_number
    """)
    con.sql(f"""
        create temp table uls_fact_microwave_path as
        with s as (
            select * from uls_pa
            where unique_system_identifier is not null and path_number is not null
            qualify row_number() over (partition by snapshot_date, unique_system_identifier, path_number
                                       order by source_family, _line_number) = 1
        )
        select s.snapshot_date, cast(strftime(s.snapshot_date, '%Y%m%d') as integer) as snapshot_date_key,
               s.unique_system_identifier, s.callsign as call_sign, l.licence_sk, l.service_group,
               l.radio_service_code, l.license_status, s.path_number, p.uls_path_sk as path_sk,
               s.transmit_location_number, s.transmit_antenna_number,
               s.receiver_location_number, s.receiver_antenna_number, s.receiver_callsign, s.path_type_desc,
               tx.structure_sk as transmit_structure_sk,
               case when tx.structure_sk is not null then tx.asr_registration_number end
                   as transmit_registration_number,
               tx.latitude as transmit_latitude,
               tx.longitude as transmit_longitude,
               rx.structure_sk as receiver_structure_sk,
               case when rx.structure_sk is not null then rx.asr_registration_number end
                   as receiver_registration_number,
               rx.latitude as receiver_latitude,
               rx.longitude as receiver_longitude,
               round({_haversine('tx.latitude', 'tx.longitude', 'rx.latitude', 'rx.longitude')} / 1000, 3)
                   as length_km,
               round({_bearing('tx.latitude', 'tx.longitude', 'rx.latitude', 'rx.longitude')}, 1)
                   as bearing_deg,
               ant.frequency_min_mhz, ant.frequency_max_mhz
        from s
        left join uls_dim_licence l on {_as_of('l', 'l.unique_system_identifier = s.unique_system_identifier')}
        left join uls_path_h p on {_as_of('p', '''p.unique_system_identifier = s.unique_system_identifier
             and p.path_number = s.path_number''')}
        left join uls_bridge_structure_location tx on tx.snapshot_date = s.snapshot_date
             and tx.unique_system_identifier = s.unique_system_identifier
             and tx.location_number = s.transmit_location_number
        left join uls_bridge_structure_location rx on rx.snapshot_date = s.snapshot_date
             and rx.unique_system_identifier = s.unique_system_identifier
             and rx.location_number = s.receiver_location_number
        left join uls_fact_antenna_snapshot ant on ant.snapshot_date = s.snapshot_date
             and ant.unique_system_identifier = s.unique_system_identifier
             and ant.location_number = s.transmit_location_number
             and ant.antenna_number = s.transmit_antenna_number
        order by s.snapshot_date, s.unique_system_identifier, s.path_number
    """)
    report = {}
    for t in GOLD_TABLES:
        tbl: pa.Table = con.sql(f"select * from {t}").to_arrow_table()
        _write(tbl, gold_root / f"{t}.parquet")
        report[t] = tbl.num_rows
    report["link"] = link_report(con)
    return report


def link_report(con) -> list[dict]:
    """ASR link rates and the distance distribution, per snapshot."""
    rows = con.sql("""
        select snapshot_date,
               count(*) as locations,
               count(asr_registration_number) as with_asr_number,
               count(structure_sk) as resolved_to_structure,
               round(100.0 * count(asr_registration_number) / nullif(count(*), 0), 1) as pct_with_asr_number,
               round(100.0 * count(structure_sk) / nullif(count(asr_registration_number), 0), 1)
                   as pct_of_cited_resolved,
               count(*) filter (where match_quality = 'confirmed') as confirmed,
               count(*) filter (where match_quality = 'near') as near,
               count(*) filter (where match_quality = 'distant') as distant,
               count(*) filter (where match_quality = 'asr_number_not_found') as asr_number_not_found,
               round(quantile_cont(distance_m, 0.5), 1) as distance_m_p50,
               round(quantile_cont(distance_m, 0.9), 1) as distance_m_p90,
               round(quantile_cont(distance_m, 0.99), 1) as distance_m_p99,
               round(max(distance_m), 1) as distance_m_max
        from uls_bridge_structure_location group by all order by snapshot_date
    """).to_arrow_table().to_pylist()
    for r in rows:
        r["snapshot_date"] = r["snapshot_date"].isoformat()
    return rows
