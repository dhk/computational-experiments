"""Column descriptions, read from ``bigquery/columns.yml``.

The YAML file is the source of truth; see its header for the lookup order. This
module only finds and renders a description. ``fccasr ddl`` writes the results
into the DDL, the BigQuery schema files and ``docs/data-dictionary.md``.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

from .schema import CODE_TABLES, FAMILIES, LAYOUTS

COLUMNS_YML = Path(__file__).resolve().parents[2] / "bigquery" / "columns.yml"
MAX_DESCRIPTION = 1024  # BigQuery's limit on a column description
_RECORD_TYPE_OF_TABLE = {"registration": "RA", "status_history_scd2": "RA", "owner_history_scd2": "EN"}


@lru_cache(maxsize=None)
def load(path: Path = COLUMNS_YML) -> dict:
    with open(path) as fh:
        return yaml.safe_load(fh)


def record_type(table: str) -> str | None:
    """FCC record type behind a table: ``reg_co`` -> ``CO``, ``registration`` -> ``RA``."""
    if table in _RECORD_TYPE_OF_TABLE:
        return _RECORD_TYPE_OF_TABLE[table]
    family, _, rt = table.partition("_")
    if family in FAMILIES and rt.upper() in LAYOUTS:
        return rt.upper()
    return None


def entry(table: str, column: str, spec: dict | None = None) -> dict:
    spec = spec or load()
    rt = record_type(table)
    for scope in ((spec.get("tables") or {}).get(table),
                  (spec.get("record_types") or {}).get(rt) if rt else None,
                  spec.get("columns")):
        if scope and column in scope:
            return scope[column]
    raise KeyError(f"no description for {table}.{column} in {COLUMNS_YML.name}")


def _codes(name: str) -> str:
    table = CODE_TABLES[name]
    return "Codes: " + "; ".join(f"{k} {v}" for k, v in table.items()) + "."


def describe(layer: str, table: str, column: str, spec: dict | None = None) -> str:
    """The description BigQuery shows for ``layer.table.column``."""
    e = entry(table, column, spec)
    parts = []
    rt = record_type(table)
    field = next((f for f in LAYOUTS[rt] if f.name == column), None) if rt else None
    is_source_field = field is not None
    if layer == "bronze" and is_source_field:
        dated = field.kind in ("date", "timestamp")
        parts.append("As delivered, text, a date as mm/dd/yyyy." if dated else "As delivered, text.")
    parts.append(" ".join(e["description"].split()))
    if e.get("codes"):
        parts.append(_codes(e["codes"]))
    if e.get("fcc_name") and is_source_field:
        parts.append(f'FCC data element: "{e["fcc_name"]}".')
    if e.get("private") and layer == "bronze":
        parts.append("Contact detail: kept only in this private bronze dataset.")
    return " ".join(parts)
