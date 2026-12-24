"""Column descriptions for the ULS tables, read from ``bigquery/uls_columns.yml``."""

from __future__ import annotations

from functools import cache
from pathlib import Path

import yaml

from .. import columns as asr_columns
from .layouts import LAYOUTS, RECORDS, SOURCE_EDITION, table_name

ULS_COLUMNS_YML = Path(__file__).resolve().parents[3] / "bigquery" / "uls_columns.yml"
_TABLE_RT = {table_name(rt): rt for rt in RECORDS} | {
    "uls_licence_history_scd2": "HD", "uls_dim_licence": "HD",
    "uls_location_history_scd2": "LO", "uls_bridge_structure_location": "LO",
    "uls_antenna_history_scd2": "AN", "uls_fact_antenna_snapshot": "AN",
    "uls_frequency_history_scd2": "FR", "uls_path_history_scd2": "PA", "uls_fact_microwave_path": "PA",
}
_GOLD = ("uls_dim_licence", "uls_bridge_structure_location", "uls_fact_antenna_snapshot",
         "uls_fact_microwave_path", "uls_fact_change")
# Shared lineage, SCD2 and rejects columns: same meaning as in the ASR tables.
_SHARED = ("snapshot_date", "_source_family", "_source_member", "_source_sha256", "_line_number",
           "_source_field_count", "_extra_fields", "attr_hash", "valid_from", "valid_to", "is_current",
           "history_source", "source_table", "column_name", "raw_value", "reason", "structure_sk",
           "snapshot_date_key")


@cache
def load(path: Path = ULS_COLUMNS_YML) -> dict:
    with open(path) as fh:
        return yaml.safe_load(fh)


def record_type(table: str) -> str | None:
    return _TABLE_RT.get(table)


def entry(table: str, column: str, spec: dict | None = None) -> dict | None:
    """The written entry for a column, or None when only the placeholder applies."""
    spec = spec or load()
    rt = record_type(table)
    for scope in ((spec.get("tables") or {}).get(table),
                  (spec.get("record_types") or {}).get(rt) if rt else None,
                  spec.get("columns")):
        if scope and column in scope:
            return scope[column]
    if table in _GOLD:  # gold tables carry columns from several record types
        for scope in (spec.get("record_types") or {}).values():
            if column in scope:
                return scope[column]
    if column in _SHARED:
        return asr_columns.entry("rejects" if table == "uls_rejects" else "uls", column)
    return None


def describe(layer: str, table: str, column: str, spec: dict | None = None) -> str:
    rt = record_type(table)
    field = next((f for f in LAYOUTS[rt] if f.name == column), None) if rt else None
    e = entry(table, column, spec)
    if e is None:
        if field is None:
            raise KeyError(f"no description for {table}.{column} in {ULS_COLUMNS_YML.name}")
        e = {"description": f"FCC ULS {rt} field {column} ({field.sql_type}), as defined in the FCC "
                            f"public access SQL definitions, edition {SOURCE_EDITION}. Not yet described here."}
    parts = []
    if layer == "bronze" and field is not None:
        parts.append("As delivered, text, a date as mm/dd/yyyy." if field.kind == "date" else "As delivered, text.")
    parts.append(" ".join(e["description"].split()))
    if e.get("private") and layer == "bronze":
        parts.append("Kept only in this private bronze dataset.")
    return " ".join(parts)
