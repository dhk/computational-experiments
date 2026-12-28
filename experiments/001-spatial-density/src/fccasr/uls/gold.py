"""ULS gold: licences, the structure link, antenna and microwave path facts.

Rebuilt from every silver snapshot each time, like the ASR gold layer, and
written to ``<data>/uls/gold/uls_<table>.parquet``. The structure link reads
the ASR gold tables (``<data>/gold``) when they exist:

* ``uls_dim_licence``: the licence SCD2 history (call sign, service, status,
  dates, and the licensee's name where it is published).
* ``uls_bridge_structure_location``: each ULS location in each snapshot with
  the ASR structure it cites, if that registration exists, and the evidence:
  distance between the two sets of coordinates and ``match_quality``.
* ``uls_fact_antenna_snapshot``: one row per antenna per snapshot, keyed to
  licence, location and structure, with pointing (azimuth, beamwidth, tilt),
  gain, height, and its frequency range and power from the frequency records.
* ``uls_fact_microwave_path``: one row per path per snapshot with both
  endpoints, their structure keys, length and bearing.
* ``uls_fact_change``: the weekly delta. One row per licence, location,
  antenna, frequency or path record added, removed or edited between two
  consecutive snapshots, read from the SCD2 histories, with the tracked
  fields that changed (:func:`change_sql`).

Filed values stay as filed, with two exceptions and some flags. A coordinate
outside -90/90 or -180/180, or not finite, is nulled with everything computed from
it, and ``coordinate_status`` says why (issue #61; silver keeps the filed value
and ``uls_rejects`` logs it). Odd frequency ranges, heights and licence dates are
kept and flagged: ``frequency_range_valid``, ``height_suspect`` and
``licence_dates_inconsistent`` (issue #69).

Nothing here models coverage. Azimuth and beamwidth say which way an antenna
points and how wide its main lobe is, as filed; they do not say how far a
signal reaches.
"""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path

from .. import duck, memtrace, scd2
from .silver import (
    ANTENNA,
    FREQUENCY,
    LICENCE,
    LOCATION,
    PATH,
    SPECS,
    coordinate_status_sql,
    history_path,
)

GOLD_TABLES = ("uls_dim_licence", "uls_bridge_structure_location", "uls_fact_antenna_snapshot",
               "uls_fact_microwave_path", "uls_fact_change")
# The weekly delta: which record each history describes, in uls_fact_change.entity.
CHANGE_ENTITIES = {LICENCE.name: "licence", LOCATION.name: "location", ANTENNA.name: "antenna",
                   FREQUENCY.name: "frequency", PATH.name: "path"}
CHANGE_TYPES = ("insert", "delete", "update")
# Key columns of uls_fact_change, in order; each entity fills the ones its key has.
CHANGE_KEYS = ("unique_system_identifier", "location_number", "antenna_number", "frequency_assigned",
               "freq_seq_id", "path_number")
# Which family a licence came from is the one service grouping the FCC files give
# directly: each complete zip holds a defined set of radio services.
SERVICE_GROUPS = {"micro": "Microwave", "cell": "Cellular (site-based)", "lmpriv": "Private land mobile",
                  "lmcomm": "Commercial land mobile", "paging": "Paging"}
# Distance between the ULS and ASR coordinates of a location that cites an ASR
# number. ULS coordinates are filed to a tenth of a second (about 3 m); older
# filings in a different datum can sit tens of metres off.
# The FCC's public page for one licence, keyed by its Unique System Identifier
# (licKey is that number). It shows the full record, licensee's name included.
ULS_RECORD_URL = "https://wireless2.fcc.gov/UlsApp/UlsSearch/license.jsp?licKey="

# Antenna azimuth codes from FCC Form 601 Schedule I, Supplementary Schedule 2,
# item 15: "For omnidirectional antennas, enter '360'" and, for a directional
# antenna without a fixed azimuth, "enter 999". The filed value stays in
# ``azimuth``; ``azimuth_code`` and ``azimuth_deg`` decode it (DHK, issue #62):
# 999 has no fixed direction; 360 is omnidirectional unless the beamwidth is a
# real sector (above 0 and below 360), when it is due north (0). Anything else
# outside 0 to under 360 is invalid. Only ``directional`` rows have a degree.
AZIMUTH_TYPE = "decimal(4,1)"  # the FCC field's own type
AZIMUTH_CODES = ("directional", "omnidirectional", "no_fixed_azimuth", "invalid", "missing")


def azimuth_code_sql(az: str = "azimuth", bw: str = "beamwidth") -> str:
    return (f"case when {az} is null then 'missing' "
            f"when {az} = 999 then 'no_fixed_azimuth' "
            f"when {az} = 360 and {bw} > 0 and {bw} < 360 then 'directional' "
            f"when {az} = 360 then 'omnidirectional' "
            f"when {az} >= 0 and {az} < 360 then 'directional' "
            f"else 'invalid' end")


def azimuth_deg_sql(az: str = "azimuth", bw: str = "beamwidth") -> str:
    return (f"case when {az} = 360 and {bw} > 0 and {bw} < 360 then cast(0 as {AZIMUTH_TYPE}) "
            f"when {az} >= 0 and {az} < 360 then {az} end")


# Anomaly flags (issue #69). None of these patterns is a documented FCC code, so
# the filed values stay as they are and a flag says "check this row".
# Frequencies: a range is not usable when either end is zero or negative (most
# likely "not entered", though no FCC source says so) or the minimum is above the
# maximum. Heights are in metres (Form 601 asks for metric values), each checked
# against its own reference, so the bands differ:
# * height_to_tip is above ground level (AGL). Negative or above 1,000 m is suspect
#   (DHK's provisional band, issue #69).
# * height_to_center_raat is the radiation centre above average terrain (AAT), not
#   above ground: the FCC's ULS electronic-filing error list names the field
#   "Height of center of radiation AAT" and, separately, "Height to tip of antenna
#   AGL" (codes 4555, 4560: https://www.fcc.gov/sites/default/files/ebf_error_codes_20201001.pdf).
#   Above average terrain a value can be negative (a valley site) or well above
#   1,000 m (a mountain site), so the band is the FCC's own filing check for most
#   services, -1,000 to +6,194 m (code 4560). Some services accept down to -6,194
#   (code 4605), so this is still a check, not a verdict.
# Licence dates: a grant later than the snapshot that first showed it, or an expiry
# or cancellation before the grant. Cancellation during processing can make the
# last two legitimate.
HEIGHT_BANDS_M = {"height_to_tip": (0, 1000), "height_to_center_raat": (-1000, 6194)}
HEIGHT_COLUMNS = tuple(HEIGHT_BANDS_M)


def frequency_range_valid_sql(lo: str = "frequency_min_mhz", hi: str = "frequency_max_mhz") -> str:
    """False when an end is zero, negative or missing, or min > max; null when no frequency was filed."""
    return (f"case when {lo} is null and {hi} is null then null "
            f"when coalesce({lo}, 0) <= 0 or coalesce({hi}, 0) <= 0 or {lo} > {hi} then false "
            f"else true end")


def height_suspect_sql(t: str = "") -> str:
    """True when any filed height is outside its band (HEIGHT_BANDS_M); null when none was filed.
    ``t`` is an optional table alias such as ``s.``."""
    bad = " or ".join(f"{t}{c} < {lo} or {t}{c} > {hi}" for c, (lo, hi) in HEIGHT_BANDS_M.items())
    none = " and ".join(f"{t}{c} is null" for c in HEIGHT_BANDS_M)
    return f"case when {none} then null when {bad} then true else false end"


def licence_dates_inconsistent_sql(t: str = "") -> str:
    """True for a grant after the snapshot that first showed it (``valid_from``), or an expiry or
    cancellation before the grant. ``t`` is an optional table alias such as ``h.``."""
    return (f"(coalesce({t}grant_date > {t}valid_from, false) "
            f"or coalesce({t}expired_date < {t}grant_date, false) "
            f"or coalesce({t}cancellation_date < {t}grant_date, false))")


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


def _bearing_deg(lat1, lon1, lat2, lon2) -> str:
    """Bearing rounded to 0.1 degree, 0 to under 360: a hair west of north rounds to 0.0, not 360.0."""
    return f"(round({_bearing(lat1, lon1, lat2, lon2)}, 1) % 360)"


def _as_of(alias: str, key_on: str, snap: str = "s.snapshot_date") -> str:
    return (f"{key_on} and {alias}.valid_from <= {snap} "
            f"and {snap} < coalesce({alias}.valid_to, date '9999-12-31')")


def _then(con, base: str, other: str, cols: str, on: str) -> None:
    """Left-join ``other`` onto every row of temp table ``base`` (aliased ``s``), adding ``cols``."""
    con.sql(f"create or replace temp table {base} as select s.*, {cols} from {base} s left join {other} on {on}")


def snapshot_pairs(snapshots) -> list[tuple[str, str]]:
    """(previous, current) for each pair of consecutive snapshot dates, oldest first."""
    snaps = sorted(set(snapshots))
    return list(pairwise(snaps))


def change_sql(spec: scd2.SCD2Spec, history: str, pairs: list[tuple[str, str]]) -> str:
    """The weekly delta for one SCD2 history: a select with uls_fact_change's columns.

    Between each pair of consecutive merged snapshots, a key whose observed
    version closed on the later date and that opened a new one on it was
    edited (``update``, with the tracked fields that differ); one that only
    closed was removed (``delete``); one that only opened was added
    (``insert``). Versions reconstructed from dated events (not ``observed``)
    are left out: they are history before the first snapshot, not a change
    between two of them. Empty when fewer than two snapshots are merged.
    """
    cols = ["change_date", "change_date_key", "previous_snapshot_date", "entity", "change_type",
            *CHANGE_KEYS, "call_sign", "changed_fields", "version_sk_before", "version_sk_after",
            "license_status_before", "license_status_after",
            "latitude_before", "longitude_before", "latitude_after", "longitude_after"]
    types = {"change_date": "date", "change_date_key": "integer", "previous_snapshot_date": "date",
             "entity": "varchar", "change_type": "varchar", "unique_system_identifier": "bigint",
             "location_number": "integer", "antenna_number": "integer",
             "frequency_assigned": "decimal(16,8)", "freq_seq_id": "integer", "path_number": "integer",
             "call_sign": "varchar", "changed_fields": "varchar", "version_sk_before": "varchar",
             "version_sk_after": "varchar", "license_status_before": "varchar",
             "license_status_after": "varchar", "latitude_before": "double", "longitude_before": "double",
             "latitude_after": "double", "longitude_after": "double"}
    if not pairs:
        return "select " + ", ".join(f"null::{types[c]} as {c}" for c in cols) + " where false"
    values = ", ".join(f"(date '{prev}', date '{cur}')" for prev, cur in pairs)
    on = " and ".join(f"c.{k} is not distinct from o.{k}" for k in spec.key)
    call = "callsign" if "callsign" in spec.carried else "call_sign"
    changed = ", ".join(f"case when c.{t} is distinct from o.{t} then '{t}' end" for t in spec.tracked)

    def both(col: str) -> str:
        return f"coalesce(o.{col}, c.{col})"

    def valid(prefix: str, col: str) -> str:
        # Same rule as every other ULS gold coordinate (issue #61): a filed value that is not a
        # location is null here and stays as filed in silver.
        status = coordinate_status_sql(f"{prefix}.latitude", f"{prefix}.longitude")
        return f"case when {status} = 'valid' then cast({prefix}.{col} as double) end"

    picked = {
        "change_date": "coalesce(o.cur, c.cur)",
        "change_date_key": "cast(strftime(coalesce(o.cur, c.cur), '%Y%m%d') as integer)",
        "previous_snapshot_date": "coalesce(o.prev, c.prev)", "entity": f"'{CHANGE_ENTITIES[spec.name]}'",
        "change_type": ("case when c.attr_hash is null then 'insert' when o.attr_hash is null then 'delete' "
                        "else 'update' end"),
        "call_sign": both(call),
        "changed_fields": f"case when c.attr_hash is not null and o.attr_hash is not null "
                          f"then concat_ws(',', {changed}) end",
        "version_sk_before": f"c.{spec.sk}", "version_sk_after": f"o.{spec.sk}",
    }
    for k in CHANGE_KEYS:
        picked[k] = both(k) if k in spec.key else "null"
    if "license_status" in spec.tracked:
        picked |= {"license_status_before": "c.license_status", "license_status_after": "o.license_status"}
    if "latitude" in spec.tracked:
        picked |= {"latitude_before": valid("c", "latitude"), "longitude_before": valid("c", "longitude"),
                   "latitude_after": valid("o", "latitude"), "longitude_after": valid("o", "longitude")}
    select = ", ".join(f"cast({picked.get(c, 'null')} as {types[c]}) as {c}" for c in cols)
    return f"""
        with p(prev, cur) as (values {values}),
        closed as (
            select h.*, p.prev, p.cur from {history} h join p on h.valid_to = p.cur
            where h.history_source = '{scd2.OBSERVED}' and h.valid_from <= p.prev
        ),
        opened as (
            select h.*, p.prev, p.cur from {history} h join p on h.valid_from = p.cur
            where h.history_source = '{scd2.OBSERVED}'
        )
        select {select}
        from closed c full outer join opened o on o.cur = c.cur and {on}
    """


def build_gold(silver_root: Path, gold_root: Path, asr_gold_root: Path | None = None) -> dict:
    silver_root, gold_root = Path(silver_root), Path(gold_root)
    asr_gold_root = Path(asr_gold_root) if asr_gold_root else gold_root
    con = duck.connect(gold_root.parent / ".duckdb_tmp")
    for t in ("uls_hd", "uls_lo", "uls_an", "uls_fr", "uls_pa"):
        con.sql(f"create view {t} as select * from read_parquet('{silver_root}/{t}/*/data.parquet', "
                f"union_by_name = true)")
    for spec in (LICENCE, LOCATION, ANTENNA, PATH):
        con.sql(f"create view {spec.name}_h as select * from read_parquet('{history_path(silver_root, spec)}')")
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

    con.sql(f"""
        create temp table uls_dim_licence as
        select h.uls_licence_sk as licence_sk, h.unique_system_identifier, h.call_sign,
               '{ULS_RECORD_URL}' || h.unique_system_identifier::varchar as uls_record_url,
               h.source_family, g.service_group, h.radio_service_code, h.license_status,
               h.grant_date, h.expired_date, h.cancellation_date, h.effective_date, h.last_action_date,
               {licence_dates_inconsistent_sql('h.')} as licence_dates_inconsistent,
               h.licensee_name, h.licensee_name_withheld, h.licensee_frn, h.licensee_applicant_type_code,
               h.valid_from, h.valid_to, h.is_current
        from uls_licence_h h left join service_groups g using (source_family)
        order by unique_system_identifier, valid_from
    """)
    con.sql(f"""
        create temp table uls_bridge_structure_location as
        with filed as (
            select snapshot_date, unique_system_identifier, location_number, call_sign, source_family,
                   asr_registration_number, latitude, longitude,
                   {coordinate_status_sql()} as coordinate_status
            from uls_lo
            where unique_system_identifier is not null and location_number is not null
            qualify row_number() over (partition by snapshot_date, unique_system_identifier, location_number
                                       order by source_family, _line_number) = 1
        ),
        -- A coordinate that is not a location is nulled here, before the ASR match,
        -- distance and every fact that reads it (issue #61). Silver keeps it as filed.
        lo as (
            select * replace (case when coordinate_status = 'valid' then latitude end as latitude,
                              case when coordinate_status = 'valid' then longitude end as longitude)
            from filed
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
               lo.latitude, lo.longitude, lo.coordinate_status, pos.asr_latitude, pos.asr_longitude,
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
    # The two facts join each snapshot row to several large tables. One query with
    # every join holds every hash table at once, which ran a 15 GB machine out of
    # memory on the real licence files; one join per step lets DuckDB spill. Each
    # join keys only on the snapshot row, so the steps give the same rows.
    con.sql("""
        create temp table _an as
        select * from uls_an
        where unique_system_identifier is not null and location_number is not null
          and antenna_number is not null
        qualify row_number() over (
            partition by snapshot_date, unique_system_identifier, location_number, antenna_number
            order by source_family, _line_number) = 1
    """)
    con.sql("""
        create temp table _an_fr as
        select snapshot_date, unique_system_identifier, location_number, antenna_number,
               min(frequency_assigned) as frequency_min_mhz,
               max(coalesce(frequency_upper_band, frequency_assigned)) as frequency_max_mhz,
               count(*) as frequency_count, max(power_erp) as max_power_erp_w, max(eirp) as max_eirp_dbm
        from uls_fr group by all
    """)
    _then(con, "_an", "_an_fr fr", "fr.frequency_min_mhz, fr.frequency_max_mhz, fr.frequency_count, "
          "fr.max_power_erp_w, fr.max_eirp_dbm",
          "fr.snapshot_date = s.snapshot_date and fr.unique_system_identifier = s.unique_system_identifier "
          "and fr.location_number = s.location_number and fr.antenna_number = s.antenna_number")
    _then(con, "_an", "uls_antenna_h a", "a.uls_antenna_sk as _antenna_sk",
          _as_of('a', 'a.unique_system_identifier = s.unique_system_identifier '
                 'and a.location_number = s.location_number and a.antenna_number = s.antenna_number'))
    _then(con, "_an", "uls_bridge_structure_location b",
          "b.structure_sk as _structure_sk, b.asr_registration_number as _asr_registration_number, "
          "b.match_quality as _match_quality, b.latitude as _latitude, b.longitude as _longitude, "
          "b.coordinate_status as _coordinate_status",
          "b.snapshot_date = s.snapshot_date and b.unique_system_identifier = s.unique_system_identifier "
          "and b.location_number = s.location_number")
    _then(con, "_an", "uls_dim_licence l",
          "l.licence_sk as _licence_sk, l.service_group as _service_group, "
          "l.radio_service_code as _radio_service_code, l.license_status as _license_status",
          _as_of('l', 'l.unique_system_identifier = s.unique_system_identifier'))
    con.sql(f"""
        create temp table uls_fact_antenna_snapshot as
        select s.snapshot_date, cast(strftime(s.snapshot_date, '%Y%m%d') as integer) as snapshot_date_key,
               s.unique_system_identifier, s.call_sign, s._licence_sk as licence_sk,
               s._service_group as service_group, s._radio_service_code as radio_service_code,
               s._license_status as license_status, s.location_number, s.antenna_number,
               s._antenna_sk as antenna_sk, s._structure_sk as structure_sk,
               s._asr_registration_number as asr_registration_number, s._match_quality as match_quality,
               s._latitude as latitude, s._longitude as longitude,
               coalesce(s._coordinate_status, 'missing') as coordinate_status,
               s.antenna_type_code, s.azimuth, {azimuth_code_sql('s.azimuth', 's.beamwidth')} as azimuth_code,
               {azimuth_deg_sql('s.azimuth', 's.beamwidth')} as azimuth_deg, s.beamwidth, s.tilt, s.gain, s.height_to_tip,
               s.height_to_center_raat, {height_suspect_sql('s.')} as height_suspect,
               s.polarization_code, s.path_number,
               s.frequency_min_mhz, s.frequency_max_mhz,
               {frequency_range_valid_sql('s.frequency_min_mhz', 's.frequency_max_mhz')} as frequency_range_valid,
               coalesce(s.frequency_count, 0) as frequency_count,
               greatest(s.maximum_erp, s.max_power_erp_w) as max_erp_w, s.max_eirp_dbm
        from _an s
        order by s.snapshot_date, s.unique_system_identifier, s.location_number, s.antenna_number
    """)
    con.sql("drop table _an; drop table _an_fr")

    con.sql("""
        create temp table _pa as
        select * from uls_pa
        where unique_system_identifier is not null and path_number is not null
        qualify row_number() over (partition by snapshot_date, unique_system_identifier, path_number
                                   order by source_family, _line_number) = 1
    """)
    _then(con, "_pa", "uls_dim_licence l",
          "l.licence_sk as _licence_sk, l.service_group as _service_group, "
          "l.radio_service_code as _radio_service_code, l.license_status as _license_status",
          _as_of('l', 'l.unique_system_identifier = s.unique_system_identifier'))
    _then(con, "_pa", "uls_path_h p", "p.uls_path_sk as _path_sk",
          _as_of('p', 'p.unique_system_identifier = s.unique_system_identifier and p.path_number = s.path_number'))
    for end in ("transmit", "receiver"):
        _then(con, "_pa", "uls_bridge_structure_location b",
              f"b.structure_sk as _{end}_structure_sk, b.asr_registration_number as _{end}_asr, "
              f"b.latitude as _{end}_latitude, b.longitude as _{end}_longitude, "
              f"b.coordinate_status as _{end}_coordinate_status",
              f"b.snapshot_date = s.snapshot_date and b.unique_system_identifier = s.unique_system_identifier "
              f"and b.location_number = s.{end}_location_number")
    _then(con, "_pa", "uls_fact_antenna_snapshot ant",
          "ant.frequency_min_mhz as _frequency_min_mhz, ant.frequency_max_mhz as _frequency_max_mhz",
          "ant.snapshot_date = s.snapshot_date and ant.unique_system_identifier = s.unique_system_identifier "
          "and ant.location_number = s.transmit_location_number "
          "and ant.antenna_number = s.transmit_antenna_number")
    con.sql(f"""
        create temp table uls_fact_microwave_path as
        select s.snapshot_date, cast(strftime(s.snapshot_date, '%Y%m%d') as integer) as snapshot_date_key,
               s.unique_system_identifier, s.callsign as call_sign, s._licence_sk as licence_sk,
               s._service_group as service_group, s._radio_service_code as radio_service_code,
               s._license_status as license_status, s.path_number, s._path_sk as path_sk,
               s.transmit_location_number, s.transmit_antenna_number,
               s.receiver_location_number, s.receiver_antenna_number, s.receiver_callsign, s.path_type_desc,
               s._transmit_structure_sk as transmit_structure_sk,
               case when s._transmit_structure_sk is not null then s._transmit_asr end
                   as transmit_registration_number,
               s._transmit_latitude as transmit_latitude,
               s._transmit_longitude as transmit_longitude,
               coalesce(s._transmit_coordinate_status, 'missing') as transmit_coordinate_status,
               s._receiver_structure_sk as receiver_structure_sk,
               case when s._receiver_structure_sk is not null then s._receiver_asr end
                   as receiver_registration_number,
               s._receiver_latitude as receiver_latitude,
               s._receiver_longitude as receiver_longitude,
               coalesce(s._receiver_coordinate_status, 'missing') as receiver_coordinate_status,
               round({_haversine('s._transmit_latitude', 's._transmit_longitude', 's._receiver_latitude', 's._receiver_longitude')} / 1000, 3)
                   as length_km,
               {_bearing_deg('s._transmit_latitude', 's._transmit_longitude', 's._receiver_latitude', 's._receiver_longitude')}
                   as bearing_deg,
               s._frequency_min_mhz as frequency_min_mhz, s._frequency_max_mhz as frequency_max_mhz,
               {frequency_range_valid_sql('s._frequency_min_mhz', 's._frequency_max_mhz')} as frequency_range_valid
        from _pa s
        order by s.snapshot_date, s.unique_system_identifier, s.path_number
    """)
    con.sql("drop table _pa")
    # The weekly delta, from the histories, which already compare each snapshot with the one before.
    with memtrace.step("uls_fact_change", con):
        parts = []
        for spec in SPECS:
            path = history_path(silver_root, spec)
            if path.exists():
                con.sql(f"create or replace view {spec.name}_h as select * from read_parquet('{path}')")
                parts.append(change_sql(spec, f"{spec.name}_h", snapshot_pairs(scd2.merged_snapshots_of(path))))
        con.sql("create temp table uls_fact_change as select * from ("
                + " union all ".join(f"select * from ({q})" for q in (parts or [change_sql(LICENCE, "", [])]))
                + ") order by change_date, entity, " + ", ".join(CHANGE_KEYS) + ", change_type")
    report = {}
    for t in GOLD_TABLES:
        with memtrace.step(f"write:{t}", con, gold_root.parent / ".duckdb_tmp"):
            report[t] = duck.copy_to(con, f"select * from {t}", gold_root / f"{t}.parquet")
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
