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
    return f"""create or replace view `{project}.{dataset}.v_tower_map`
options (description = "{VIEW_DESCRIPTION}")
as
select t.*,
       st_geogpoint(t.longitude, t.latitude) as position,
       {structure_type_case('t.structure_type')} as structure_type_label,
       concat(cast(t.latitude as string), ',', cast(t.longitude as string)) as lat_long
from (
{inner}
) t
"""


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
    and license_status = 'A' and latitude is not null and longitude is not null
    and azimuth_code = 'directional' and azimuth_deg is not null and beamwidth > 0 and beamwidth < 360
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
         array_agg(st_geogpoint(
           (lon1 + atan2(sin(b) * sin(d) * cos(lat1),
                         cos(d) - sin(lat1) * sin(asin(sin(lat1) * cos(d) + cos(lat1) * sin(d) * cos(b))))) * {deg},
           asin(sin(lat1) * cos(d) + cos(lat1) * sin(d) * cos(b)) * {deg}) order by i) as edge
  from pts group by 1, 2, 3, 4
)
-- safe. turns a ring BigQuery rejects into a null wedge rather than a failed query.
-- ST_MAKEPOLYGON takes the smaller of the two regions a ring bounds, which is the wedge.
select a.*,
       safe.st_makepolygon(st_makeline(array_concat(
         [st_geogpoint(a.longitude, a.latitude)], arc.edge, [st_geogpoint(a.longitude, a.latitude)]))) as wedge,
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
       st_makeline(st_geogpoint(p.transmit_longitude, p.transmit_latitude),
                   st_geogpoint(p.receiver_longitude, p.receiver_latitude)) as path
from `{project}.{dataset}.uls_fact_microwave_path` p
where p.snapshot_date = (select max(snapshot_date) from `{project}.{dataset}.uls_fact_microwave_path`)
  and p.license_status = 'A'
  and p.transmit_latitude is not null and p.receiver_latitude is not null
"""


def view_commands(project: str, dataset: str = GOLD_DATASET, beams: bool = False) -> list[list[str]]:
    """The tower map view, plus the wedge and path views once the ULS gold tables are loaded."""
    sqls = [tower_map_view_sql(project, dataset)]
    if beams:
        sqls += [beam_wedge_view_sql(project, dataset), microwave_path_view_sql(project, dataset)]
    return [["bq", f"--project_id={project}", f"--location={LOCATION}", "query", "--use_legacy_sql=false", sql]
            for sql in sqls]
