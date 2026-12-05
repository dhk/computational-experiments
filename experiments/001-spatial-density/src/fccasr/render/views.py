"""BigQuery views shaped for Data Studio (formerly Looker Studio) maps.

``v_tower_map`` has one row per structure at the latest snapshot, with a
``position`` GEOGRAPHY point and the filter fields as plain columns. Data Studio's
Google Maps chart takes either latitude and longitude (up to 1 million bubbles)
or a GEOGRAPHY field (up to 1 million vertices per layer).

Beam wedges and microwave paths become views here once the ULS licence tables
from issue #7 exist; the wedge geometry is ``data.wedge``.
"""

from __future__ import annotations

from ..bigquery import LOCATION
from ..schema import STRUCTURE_TYPES
from .data import bigquery_tower_sql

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


def tower_map_view_sql(project: str, dataset: str = "fcc_asr") -> str:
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


def view_commands(project: str, dataset: str = "fcc_asr") -> list[list[str]]:
    return [["bq", f"--project_id={project}", f"--location={LOCATION}", "query", "--use_legacy_sql=false",
             tower_map_view_sql(project, dataset)]]
