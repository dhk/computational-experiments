"""BigQuery DDL, descriptions and loads for the ULS tables.

ULS tables go into the same three datasets as ASR, prefixed ``uls_``, so the
structure link joins within a dataset and bronze's privacy is set in one place:
``fcc_wireless_bronze`` (private), ``fcc_wireless_silver`` and ``fcc_wireless`` (gold).
Output: ``bigquery/ddl/uls_<layer>.sql``, ``bigquery/schema/<layer>/uls_*.json``
and ``docs/uls-data-dictionary.md``.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import tempfile
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from ..bigquery import (
    _LEGACY_TYPES,
    DATASETS,
    DEFAULT_PROJECT,
    EXPERIMENT_DIR,
    LOCATION,
    SCHEMA_DIR,
    _sql_string,
    bq_type,
)
from . import columns
from .gold import GOLD_TABLES
from .layouts import RECORDS, SOURCE_DDL_URL, table_name
from .silver import SPECS

DDL_DIR = EXPERIMENT_DIR / "bigquery" / "ddl"
DICTIONARY = EXPERIMENT_DIR / "docs" / "uls-data-dictionary.md"
BRONZE_TABLES = [table_name(rt) for rt in RECORDS]
SILVER_PER_SNAPSHOT = BRONZE_TABLES + ["uls_rejects"]
SILVER_CUMULATIVE = [f"{s.name}_history_scd2" for s in SPECS]
DESCRIPTIONS = {
    "uls_rejects": "ULS values that failed to parse or a range check, per snapshot.",
    "uls_licence_history_scd2": "ULS licence history, SCD Type 2: status, service, dates and organisational licensee.",
    "uls_location_history_scd2": "ULS location history, SCD Type 2: coordinates, cited ASR number and heights.",
    "uls_antenna_history_scd2": "ULS antenna history, SCD Type 2: azimuth, beamwidth, gain, tilt and heights.",
    "uls_frequency_history_scd2": "ULS frequency history, SCD Type 2: assigned frequency and power.",
    "uls_path_history_scd2": "ULS microwave path history, SCD Type 2: transmit and receive ends.",
    "uls_dim_licence": "ULS licence dimension (SCD Type 2); licensee names for organisations only.",
    "uls_bridge_structure_location": "ULS locations per snapshot linked to the ASR structure they cite, with distance and match quality.",
    "uls_fact_antenna_snapshot": "One row per licensed antenna per snapshot: pointing, gain, height, frequency range and power. Nominal, not coverage.",
    "uls_fact_microwave_path": "One row per microwave path per snapshot with both ends, length and bearing.",
}


def layer_tables(layer: str) -> list[str]:
    if layer == "bronze":
        return list(BRONZE_TABLES)
    if layer == "silver":
        return SILVER_PER_SNAPSHOT + SILVER_CUMULATIVE
    return list(GOLD_TABLES)


def table_description(layer: str, table: str) -> str:
    desc = DESCRIPTIONS.get(table)
    if desc is None:
        rt = table.split("_", 1)[1].upper()
        kind = "As delivered, every field as text" if layer == "bronze" else "Typed"
        desc = f"{kind}: FCC ULS {rt} licence records from every family file, per snapshot ({SOURCE_DDL_URL})."
    return desc.replace('"', "'")


def _partition(table: str, schema: pa.Schema) -> str:
    clauses = []
    if "snapshot_date" in schema.names:
        clauses.append("PARTITION BY snapshot_date")
    if "unique_system_identifier" in schema.names:
        clauses.append("CLUSTER BY unique_system_identifier")
    return "\n".join(clauses)


def table_ddl(project: str, layer: str, table: str, schema: pa.Schema) -> str:
    cols = ",\n".join(f"  `{f.name}` {bq_type(f.type)} OPTIONS (description = "
                      f"{_sql_string(columns.describe(layer, table, f.name))})" for f in schema)
    parts = [f"CREATE TABLE IF NOT EXISTS `{project}.{DATASETS[layer]}.{table}` (\n{cols}\n)"]
    if p := _partition(table, schema):
        parts.append(p)
    parts.append(f'OPTIONS (description = "{table_description(layer, table)}");')
    return "\n".join(parts)


def table_schema_json(layer: str, table: str, schema: pa.Schema) -> list[dict]:
    return [{"name": f.name, "type": _LEGACY_TYPES.get(bq_type(f.type), bq_type(f.type)),
             "mode": "NULLABLE", "description": columns.describe(layer, table, f.name)} for f in schema]


def sample_schemas() -> dict[str, dict[str, pa.Schema]]:
    """Build the ASR and ULS synthetic samples and read every ULS output schema."""
    from .. import pipeline as asr_pipeline
    from .. import sample as asr_sample
    from . import pipeline, sample

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "data"
        asr_sample.write_sample(root / "raw")
        asr_pipeline.rebuild(root)
        sample.write_sample(pipeline.paths(root)["raw"])
        pipeline.rebuild(root)
        p = pipeline.paths(root)
        out: dict[str, dict[str, pa.Schema]] = {"bronze": {}, "silver": {}, "gold": {}}
        for t in BRONZE_TABLES:
            out["bronze"][t] = pq.read_schema(max((p["bronze"] / t).glob("*/micro.parquet")))
        for t in SILVER_PER_SNAPSHOT:
            out["silver"][t] = pq.read_schema(max((p["silver"] / t).glob("*/data.parquet")))
        for t in SILVER_CUMULATIVE:
            out["silver"][t] = pq.read_schema(p["silver"] / f"{t}.parquet")
        for t in GOLD_TABLES:
            out["gold"][t] = pq.read_schema(p["gold"] / f"{t}.parquet")
    return {layer: {n: s.remove_metadata() for n, s in tables.items()} for layer, tables in out.items()}


def render_dictionary(schemas) -> str:
    out = ["# ULS data dictionary", "",
           "Generated by `uv run fccasr uls-ddl` from `bigquery/uls_columns.yml`; do not edit by hand.", ""]
    for layer, tables in schemas.items():
        out += [f"## {layer.capitalize()} (`{DATASETS[layer]}`)", ""]
        for t, schema in sorted(tables.items()):
            out += [f"### {t}", "", table_description(layer, t), "", "| Column | Type | Description |", "|---|---|---|"]
            out += [f"| `{f.name}` | {bq_type(f.type)} | {columns.describe(layer, t, f.name).replace('|', chr(92) + '|')} |"
                    for f in schema]
            out.append("")
    return "\n".join(out)


def write_ddl(out_dir: Path = DDL_DIR, project: str = DEFAULT_PROJECT, schema_dir: Path = SCHEMA_DIR,
              dictionary: Path = DICTIONARY) -> list[Path]:
    schemas = sample_schemas()
    header = ("-- Generated by `fccasr uls-ddl`; do not edit by hand.\n"
              "-- ULS licence tables. Creates tables only; datasets and access are set by `fccasr datasets`.\n")
    written = []
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    for layer, tables in schemas.items():
        p = Path(out_dir) / f"uls_{layer}.sql"
        p.write_text(header + "\n\n".join(table_ddl(project, layer, t, s) for t, s in sorted(tables.items())) + "\n")
        written.append(p)
        (Path(schema_dir) / layer).mkdir(parents=True, exist_ok=True)
        for t, schema in tables.items():
            sp = Path(schema_dir) / layer / f"{t}.json"
            sp.write_text(json.dumps(table_schema_json(layer, t, schema), indent=2) + "\n")
            written.append(sp)
    Path(dictionary).write_text(render_dictionary(schemas) + "\n")
    written.append(Path(dictionary))
    return written


def apply_ddl(ddl_dir: Path = DDL_DIR, project: str = DEFAULT_PROJECT, execute: bool = False) -> None:
    for layer in DATASETS:
        path = Path(ddl_dir) / f"uls_{layer}.sql"
        cmd = ["bq", f"--project_id={project}", f"--location={LOCATION}", "query", "--use_legacy_sql=false"]
        print(shlex.join(cmd) + " < " + shlex.quote(str(path)))
        if execute:
            with open(path) as fh:
                subprocess.run(cmd, stdin=fh, check=True)


def describe_command(layer: str, table: str, project: str = DEFAULT_PROJECT, schema_dir: Path = SCHEMA_DIR):
    return ["bq", f"--project_id={project}", "update", "--description", table_description(layer, table),
            f"--schema={Path(schema_dir) / layer / f'{table}.json'}", f"{project}:{DATASETS[layer]}.{table}"]


def describe_commands(project: str = DEFAULT_PROJECT, layers=("bronze", "silver", "gold")):
    return [describe_command(layer, t, project) for layer in layers for t in layer_tables(layer)]


def load_commands(data_root: Path, snapshot_date: date, project: str = DEFAULT_PROJECT,
                  layers=("bronze", "silver", "gold")) -> list[list[str]]:
    """``bq load`` for one ULS snapshot. Bronze loads every family file into the date's partition."""
    from .pipeline import paths
    p = paths(data_root)
    snap, decorator = snapshot_date.isoformat(), snapshot_date.strftime("%Y%m%d")
    base = ["bq", f"--project_id={project}", f"--location={LOCATION}", "load", "--source_format=PARQUET"]
    cmds = []
    if "bronze" in layers:
        for t in BRONZE_TABLES:
            files = sorted((p["bronze"] / t / snap).glob("*.parquet"))
            for i, f in enumerate(files):
                # The first file replaces the partition; the rest append to it.
                flag = ["--replace"] if i == 0 else []
                cmds.append(base + flag + [f"{project}:{DATASETS['bronze']}.{t}${decorator}", str(f)])
    if "silver" in layers:
        for t in SILVER_PER_SNAPSHOT:
            f = p["silver"] / t / snap / "data.parquet"
            if f.exists():
                cmds.append(base + ["--replace", f"{project}:{DATASETS['silver']}.{t}${decorator}", str(f)])
    whole = ([("silver", t, p["silver"] / f"{t}.parquet") for t in SILVER_CUMULATIVE] if "silver" in layers else []) \
        + ([("gold", t, p["gold"] / f"{t}.parquet") for t in GOLD_TABLES] if "gold" in layers else [])
    for layer, t, f in whole:
        if f.exists():
            cmds.append(base + ["--replace", f"{project}:{DATASETS[layer]}.{t}", str(f)])
            cmds.append(describe_command(layer, t, project))
    return cmds
