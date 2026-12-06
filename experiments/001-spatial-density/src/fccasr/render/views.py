"""BigQuery views shaped for Data Studio (formerly Looker Studio) maps.

``v_tower_map`` has one row per structure at the latest snapshot, with a
``position`` GEOGRAPHY point and the filter fields as plain columns. Data Studio's
Google Maps chart takes either latitude and longitude (up to 1 million bubbles)
or a GEOGRAPHY field (up to 1 million vertices per layer).

``v_beam_wedge`` draws each active licensed antenna with an azimuth and a
beamwidth below 360 degrees as a nominal sector polygon of fixed radius
(:data:`WEDGE_KM`), the same geometry as ``data.wedge``. ``v_microwave_path``
draws each active microwave path as a line from transmitter to receiver. Both
read the latest ULS snapshot. They are drawing aids, not coverage.

Every geography constructor is guarded (issue #63). ``ST_GEOGPOINT`` raises on a
latitude outside [-90, 90] and silently wraps a longitude outside [-180, 180], so one
bad row in a snapshot would either fail every map query or draw in the wrong place.
The views first admit only rows whose coordinates are finite and in range
(:func:`coordinate_ok`), and then use the ``SAFE.`` forms of the constructors as a
second line of defence, so anything that still slips through becomes a NULL
geography rather than an error. ``v_tower_map`` keeps every structure and leaves
its geography NULL; ``v_beam_wedge`` and ``v_microwave_path`` leave out rows they
cannot draw, so they count drawable antennas and paths, not all of them.
"""

from __future__ import annotations

import math

from ..bigquery import GOLD_DATASET, LOCATION
from ..schema import STRUCTURE_TYPES
from .data import NOMINAL_NOTE, bigquery_tower_sql

WEDGE_KM = 5
WEDGE_STEPS = 8

VIEW_DESCRIPTION = ("Current FCC-registered antenna structures for mapping: one row per structure at the "
                    "latest snapshot. Source: FCC Antenna Structure Registration. CC BY 4.0.")


def finite(expr: str) -> str:
    """True only for a finite number. ``x - x`` is NaN for NaN and for either infinity,
    and NaN never equals 0; NULL stays NULL, which WHERE and CASE treat as false.
    Same result in BigQuery and DuckDB, so the tests can run the predicates."""
    return f"{expr} - {expr} = 0"


def coordinate_ok(lat: str, lon: str) -> str:
    """Latitude and longitude both present, finite and in range."""
    return (f"({lat} between -90 and 90 and {lon} between -180 and 180 "
            f"and {finite(lat)} and {finite(lon)})")


def beam_wedge_input_predicate(alias: str = "") -> str:
    """Rows ``v_beam_wedge`` draws: active, directional with a decoded azimuth (PR 75),
    a beamwidth strictly between 0 and 360, and a site that :func:`coordinate_ok`."""
    c = f"{alias}." if alias else ""
    return (f"{c}license_status = 'A' and {coordinate_ok(c + 'latitude', c + 'longitude')}\n"
            f"    and {c}azimuth_code = 'directional' and {c}azimuth_deg >= 0 and {c}azimuth_deg < 360\n"
            f"    and {c}beamwidth > 0 and {c}beamwidth < 360")


def microwave_path_predicate(alias: str = "") -> str:
    """Rows ``v_microwave_path`` draws: active, with both endpoints present and in range."""
    c = f"{alias}." if alias else ""
    return (f"{c}license_status = 'A'\n"
            f"  and {coordinate_ok(c + 'transmit_latitude', c + 'transmit_longitude')}\n"
            f"  and {coordinate_ok(c + 'receiver_latitude', c + 'receiver_longitude')}")


def structure_type_case(column: str = "structure_type") -> str:
    whens = "\n".join(f"    when '{k}' then '{v}'" for k, v in STRUCTURE_TYPES.items())
    return (f"case upper(trim({column}))\n{whens}\n"
            f"    else case when regexp_contains(upper({column}), r'^[0-9]+GTA[0-9]*$') then 'Guyed tower array'\n"
            f"              when regexp_contains(upper({column}), r'^[0-9]+LTA[0-9]*$') then 'Lattice tower array'\n"
            f"              when regexp_contains(upper({column}), r'^[0-9]+MTA[0-9]*$') then 'Monopole array'\n"
            f"              when regexp_contains(upper({column}), r'^[0-9]+TA[0-9]*$') then 'Antenna tower array'\n"
            f"              when regexp_contains(upper({column}), r'^[0-9]+[A-Z]+$') then 'Multiple structures'\n"
            f"              when {column} is null then 'Unknown' else 'Other' end\n  end")


def tower_map_view_sql(project: str, dataset: str = GOLD_DATASET) -> str:
    inner = bigquery_tower_sql(project, dataset).strip().rstrip(";")
    inner = inner.replace("order by f.registration_number", "")
    ok = coordinate_ok("t.latitude", "t.longitude")
    return f"""create or replace view `{project}.{dataset}.v_tower_map`
options (description = "{VIEW_DESCRIPTION}")
as
-- One row per structure, kept even when its coordinates are bad; position and
-- lat_long are NULL then. latitude and longitude stay as filed.
select t.*,
       case when {ok} then safe.st_geogpoint(t.longitude, t.latitude) end as position,
       {structure_type_case('t.structure_type')} as structure_type_label,
       case when {ok} then concat(cast(t.latitude as string), ',', cast(t.longitude as string)) end as lat_long
from (
{inner}
) t
"""


# One arc point of a wedge, in radians, from the site (lat1, lon1), the angular radius d
# and the bearing b: the same great-circle step as ``data.wedge``. Plain SQL that
# BigQuery and DuckDB both run, so the tests can check it against ``data.wedge``.
ARC_LAT2_SQL = "asin(greatest(-1.0, least(1.0, sin(lat1) * cos(d) + cos(lat1) * sin(d) * cos(b))))"
ARC_LON2_SQL = "lon1 + atan2(sin(b) * sin(d) * cos(lat1), cos(d) - sin(lat1) * sin(lat2))"


def beam_wedge_view_sql(project: str, dataset: str = GOLD_DATASET, km: float = WEDGE_KM,
                        steps: int = WEDGE_STEPS) -> str:
    desc = (f"Nominal beam wedges, {km:g} km radius, one per active licensed antenna at the latest ULS snapshot. "
            + NOMINAL_NOTE + " Source: FCC Universal Licensing System. CC BY 4.0.").replace('"', "'")
    r = 6371.0088
    # BigQuery has no RADIANS() or DEGREES(), so convert with constants.
    rad, deg = repr(math.pi / 180), repr(180 / math.pi)
    return f"""create or replace view `{project}.{dataset}.v_beam_wedge`
options (description = "{desc}")
as
with a as (
  select * from `{project}.{dataset}.uls_fact_antenna_snapshot`
  where snapshot_date = (select max(snapshot_date) from `{project}.{dataset}.uls_fact_antenna_snapshot`)
    and {beam_wedge_input_predicate()}
),
pts as (
  select a.snapshot_date, a.unique_system_identifier, a.location_number, a.antenna_number, i,
         a.latitude * {rad} as lat1, a.longitude * {rad} as lon1, {km} / {r} as d,
         (cast(a.azimuth_deg as float64) - cast(a.beamwidth as float64) / 2
          + cast(a.beamwidth as float64) * i / {steps}) * {rad} as b
  from a, unnest(generate_array(0, {steps})) as i
),
arc as (
  select snapshot_date, unique_system_identifier, location_number, antenna_number,
         array_agg(safe.st_geogpoint(
           ({ARC_LON2_SQL}) * {deg}, lat2 * {deg}) ignore nulls order by i) as edge
  from (
    -- Clamp before ASIN: near a pole rounding can push the sine just past 1, and ASIN
    -- raises outside [-1, 1], which SAFE. on the outer constructor does not catch.
    select *, {ARC_LAT2_SQL} as lat2
    from pts
  )
  group by 1, 2, 3, 4
)
-- safe. turns a ring BigQuery rejects into a null wedge rather than a failed query, and a
-- wedge missing an arc point is NULL rather than a different shape.
-- ST_MAKEPOLYGON takes the smaller of the two regions a ring bounds, which is the wedge.
select a.*,
       case when array_length(arc.edge) = {steps + 1} then
         safe.st_makepolygon(safe.st_makeline(array_concat(
           [safe.st_geogpoint(a.longitude, a.latitude)], arc.edge, [safe.st_geogpoint(a.longitude, a.latitude)])))
       end as wedge,
       {km} as wedge_radius_km
from a join arc using (snapshot_date, unique_system_identifier, location_number, antenna_number)
"""


def microwave_path_view_sql(project: str, dataset: str = GOLD_DATASET) -> str:
    desc = ("Active microwave paths at the latest ULS snapshot, one line from transmitter to receiver. "
            "Source: FCC Universal Licensing System. CC BY 4.0.")
    return f"""create or replace view `{project}.{dataset}.v_microwave_path`
options (description = "{desc}")
as
select p.*,
       safe.st_makeline(safe.st_geogpoint(p.transmit_longitude, p.transmit_latitude),
                        safe.st_geogpoint(p.receiver_longitude, p.receiver_latitude)) as path
from `{project}.{dataset}.uls_fact_microwave_path` p
where p.snapshot_date = (select max(snapshot_date) from `{project}.{dataset}.uls_fact_microwave_path`)
  and {microwave_path_predicate('p')}
"""


def view_commands(project: str, dataset: str = GOLD_DATASET, beams: bool = False) -> list[list[str]]:
    """The tower map view, plus the wedge and path views once the ULS gold tables are loaded."""
    sqls = [tower_map_view_sql(project, dataset)]
    if beams:
        sqls += [beam_wedge_view_sql(project, dataset), microwave_path_view_sql(project, dataset)]
    return [["bq", f"--project_id={project}", f"--location={LOCATION}", "query", "--use_legacy_sql=false", sql]
            for sql in sqls]
