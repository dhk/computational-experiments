"""BigQuery DDL and load commands, as in Experiment 001.

The DDL is generated from the Parquet schemas the pipeline writes for the
synthetic sample, and a test fails if the checked-in DDL drifts. Nothing here
talks to Google Cloud unless ``execute=True`` is passed. Public read is only
ever offered on silver and gold; bronze stays private because it holds
CPT-coded rows from the ASP files, which the AMA's licence does not allow us
to republish (design note, section 4).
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

from .columns import describe
from .gold import GOLD_TABLES
from .silver import HISTORIES
from .sources import SOURCES

DEFAULT_PROJECT = "computational-experiments"
LOCATION = "US"
DATASETS = {"bronze": "ndc_bronze", "silver": "ndc_silver", "gold": "ndc"}
PUBLIC_LAYERS = ("silver", "gold")  # bronze keeps CPT rows and stays private
PUBLIC_MEMBER = "specialGroup:allAuthenticatedUsers"  # any Google account; queries bill the reader
PUBLIC_ROLE = "roles/bigquery.dataViewer"
LICENCE_URL = "https://creativecommons.org/licenses/by/4.0/"
CREDIT = ("Dave Holmes-Kinsella (github.com/dhk/computational-experiments), from U.S. Food and Drug "
          "Administration, National Library of Medicine and Centers for Medicare & Medicaid Services public data")
NLM_STATEMENT = ("This product uses publicly available data courtesy of the U.S. National Library of Medicine "
                 "(NLM), National Institutes of Health, Department of Health and Human Services; NLM is not "
                 "responsible for the product and does not endorse or recommend this or any other product.")
CAVEATS = ("Not endorsed by FDA or CMS. An NDC listing does not denote FDA approval or Medicare or Medicaid "
           "coverage. Medicaid utilisation cells under 11 are suppressed by CMS and stay null. CPT-coded "
           "rows are withheld.")
_PUBLIC_NOTE = (f" Licensed CC BY 4.0 ({LICENCE_URL}). Credit: {CREDIT}. {NLM_STATEMENT} {CAVEATS} The source "
                "data are U.S. Government works; the licence covers this derived dataset.")
DATASET_DESCRIPTIONS = {
    "bronze": ("NDC drug crosswalk raw files, every source file and field as delivered (bronze). Private: "
               "includes CPT-coded rows from CMS ASP files, which are not published."),
    "silver": "NDC drug crosswalk typed tables, rejects and SCD Type 2 histories (silver)." + _PUBLIC_NOTE,
    "gold": "NDC drug crosswalk star schema (gold): packages, products, labelers, substances, classes, "
            "RxNorm, HCPCS, NADAC prices, ASP limits and Medicaid utilisation." + _PUBLIC_NOTE,
}
SILVER_PER_SNAPSHOT = (
    "product", "product_substance", "product_pharm_class", "product_route", "package", "labeler", "nsde",
    "package_status", "rxnorm_concept", "ndc_rxcui", "rxnorm_relationship", "nadac", "asp_payment_limit",
    "asp_ndc_hcpcs", "mdrp_product", "sdud", "rejects",
)
SILVER_CUMULATIVE = tuple(f"{name}_history" for name in HISTORIES)

DESCRIPTIONS = {
    "product": "FDA NDC Directory products, listed and excluded, one row per ndc_product11 per snapshot.",
    "product_substance": "Active substances and strengths split from the FDA product record.",
    "product_pharm_class": "FDA pharmacologic classes (EPC, MoA, PE, CS) split from the FDA product record.",
    "product_route": "Routes of administration split from the FDA product record.",
    "package": "FDA NDC Directory packages, listed and excluded, one row per ndc11 per snapshot.",
    "labeler": "Labeler code and its most common name in the snapshot.",
    "nsde": "FDA NDC SPL Data Elements: marketing, inactivation and reactivation dates and billing unit.",
    "package_status": "Every ndc11 known to the Directory or NSDE, with Directory status (listed, excluded_X, absent).",
    "rxnorm_concept": "RxNorm concepts from the Current Prescribable Content (public domain).",
    "ndc_rxcui": "RxNorm's NDC to RxCUI mapping (SAB RXNORM, unsuppressed).",
    "rxnorm_relationship": "RxNorm relationships between concepts (SAB RXNORM).",
    "nadac": "CMS National Average Drug Acquisition Cost rows as delivered in the snapshot, typed.",
    "asp_payment_limit": "CMS Medicare Part B ASP payment limits, HCPCS Level II only; CPT rows withheld.",
    "asp_ndc_hcpcs": "CMS ASP NDC-HCPCS crosswalk, HCPCS Level II only; CPT rows withheld.",
    "mdrp_product": "CMS Medicaid Drug Rebate Program product file, latest quarter per ndc11.",
    "sdud": "CMS Medicaid State Drug Utilization Data; CMS suppresses counts under 11, kept null.",
    "rejects": "Values that failed to parse or validate, per snapshot. CPT codes are counted, never shown.",
    "dim_date": "Calendar dimension.",
    "dim_labeler": "Labeler dimension (SCD Type 2): renames and acquisitions appear as new versions.",
    "dim_product": "Product dimension (SCD Type 2), keyed on ndc_product11.",
    "dim_package": "Package dimension (SCD Type 2), keyed on ndc11, with delivered NDC, layout and ndc12.",
    "dim_substance": "Active substances by name.",
    "dim_pharm_class": "FDA pharmacologic classes.",
    "dim_rxnorm_concept": "RxNorm concepts (prescribable subset, RxNorm's own names only), SCD Type 2.",
    "dim_hcpcs": "HCPCS Level II codes and descriptors from the ASP files, SCD Type 2.",
    "dim_medicaid_rebate": "Medicaid Drug Rebate Program status per package NDC (COD status, termination), SCD Type 2.",
    "bridge_product_substance": "Product to substance, with strength, SCD Type 2 validity.",
    "bridge_product_pharm_class": "Product to FDA pharmacologic class, SCD Type 2 validity.",
    "bridge_ndc_rxcui": "Package to RxNorm concept, SCD Type 2 validity.",
    "bridge_ndc_hcpcs": "Package to HCPCS code with billing units, SCD Type 2 validity.",
    "fact_package_snapshot": "One row per package per weekly snapshot, with as-of keys and the NADAC price in effect.",
    "fact_package_change": "New, discontinued, excluded, reactivated and removed packages; labeler renames; class and RxCUI changes.",
    "fact_nadac_price": "NADAC per unit per ndc11 per effective date (latest as-of date wins).",
    "fact_asp_payment_limit": "ASP payment limit per HCPCS Level II code per quarter.",
    "fact_medicaid_utilisation": "Medicaid units, prescriptions and spend per ndc11, state, quarter and utilisation type; suppressed cells null.",
    "ndc_wide": "One current row per package with product, labeler, substances, classes, RxCUIs, HCPCS and NADAC flattened.",
}

_MONTHLY = {"fact_nadac_price": "effective_date", "fact_medicaid_utilisation": "quarter_start_date",
            "fact_asp_payment_limit": "quarter_start_date"}


def bq_type(t: pa.DataType) -> str:
    if pa.types.is_string(t) or pa.types.is_large_string(t):
        return "STRING"
    if pa.types.is_integer(t):
        return "INT64"
    if pa.types.is_floating(t):
        return "FLOAT64"
    if pa.types.is_decimal(t):
        return "NUMERIC"
    if pa.types.is_date(t):
        return "DATE"
    if pa.types.is_timestamp(t):
        return "TIMESTAMP"
    if pa.types.is_boolean(t):
        return "BOOL"
    raise TypeError(f"no BigQuery mapping for {t}")


def _partition(table: str, schema: pa.Schema) -> str:
    names = schema.names
    clauses = []
    if table in _MONTHLY:
        clauses.append(f"PARTITION BY DATE_TRUNC({_MONTHLY[table]}, MONTH)")
    elif "snapshot_date" in names:
        clauses.append("PARTITION BY snapshot_date")
    elif "change_date" in names:
        clauses.append("PARTITION BY change_date")
    cluster = [c for c in ("ndc11", "ndc_product11", "hcpcs_code", "labeler_code", "rxcui", "rxcui1") if c in names][:1]
    if cluster:
        clauses.append(f"CLUSTER BY {cluster[0]}")
    return "\n".join(clauses)


def _sql_str(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', "'")


def table_description(layer: str, table: str) -> str:
    desc = DESCRIPTIONS.get(table)
    if desc is None and layer == "bronze":
        desc = f"As delivered, every field as text: {table}, per snapshot."
    elif desc is None:
        desc = f"SCD Type 2 history: {table.removesuffix('_history')}. valid_from/valid_to are observation dates."
    return desc


def column_description(layer: str, table: str, column: str) -> str:
    desc = describe(layer, table, column)
    if not desc:
        raise KeyError(f"no description for {layer}.{table}.{column}: add one to ndcx/columns.py")
    return desc


def table_ddl(project: str, layer: str, table: str, schema: pa.Schema) -> str:
    cols = ",\n".join(
        f'  `{f.name}` {bq_type(f.type)} OPTIONS (description = "{_sql_str(column_description(layer, table, f.name))}")'
        for f in schema)
    parts = [f"CREATE TABLE IF NOT EXISTS `{project}.{DATASETS[layer]}.{table}` (\n{cols}\n)"]
    if p := _partition(table, schema):
        parts.append(p)
    parts.append(f'OPTIONS (description = "{_sql_str(table_description(layer, table))}");')
    return "\n".join(parts)


# BigQuery reports column types by their legacy names in `bq show`.
_LEGACY = {"INT64": "INTEGER", "FLOAT64": "FLOAT", "BOOL": "BOOLEAN"}


def table_definition(layer: str, table: str, schema: pa.Schema) -> dict:
    """The repo's definition of one table: its description and every column, in order."""
    return {
        "description": table_description(layer, table),
        "fields": [{"name": f.name, "type": _LEGACY.get(bq_type(f.type), bq_type(f.type)), "mode": "NULLABLE",
                    "description": column_description(layer, table, f.name)} for f in schema],
    }


def render_definitions(schemas=None) -> dict[str, str]:
    schemas = schemas or sample_schemas()
    return {layer: json.dumps({t: table_definition(layer, t, s) for t, s in sorted(tables.items())},
                              indent=2) + "\n"
            for layer, tables in schemas.items()}


def sample_schemas() -> dict[str, dict[str, pa.Schema]]:
    """Build the synthetic sample and read the schema of every output table."""
    from . import pipeline, sample

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "data"
        sample.write_sample(root / "raw")
        pipeline.rebuild(root)
        out: dict[str, dict[str, pa.Schema]] = {"bronze": {}, "silver": {}, "gold": {}}

        def first(layer: str, t: str) -> Path:
            # The first sample snapshot has every source.
            return sorted((root / layer / t).glob("*/data.parquet"))[0]

        for s in SOURCES:
            out["bronze"][s.table] = pq.read_schema(first("bronze", s.table))
        for t in SILVER_PER_SNAPSHOT:
            out["silver"][t] = pq.read_schema(first("silver", t))
        for t in SILVER_CUMULATIVE:
            out["silver"][t] = pq.read_schema(root / "silver" / f"{t}.parquet")
        for t in GOLD_TABLES:
            out["gold"][t] = pq.read_schema(root / "gold" / f"{t}.parquet")
    for layer in out.values():
        for name, schema in layer.items():
            layer[name] = schema.remove_metadata()
    return out


def render_ddl(project: str = DEFAULT_PROJECT, schemas=None) -> dict[str, str]:
    schemas = schemas or sample_schemas()
    header = ("-- Generated by `ndcx ddl`; do not edit by hand.\n"
              "-- Creates tables only. Datasets and access are created separately (bigquery/README.md).\n")
    return {
        layer: header + "\n\n".join(table_ddl(project, layer, t, s) for t, s in sorted(tables.items())) + "\n"
        for layer, tables in schemas.items()
    }


def write_ddl(out_dir: Path, project: str = DEFAULT_PROJECT, schema_dir: Path | None = None) -> list[Path]:
    """Write ddl/*.sql and the table definitions bq-sync applies, schemas/*.json."""
    out_dir = Path(out_dir)
    schema_dir = Path(schema_dir) if schema_dir else out_dir.parent / "schemas"
    out_dir.mkdir(parents=True, exist_ok=True)
    schema_dir.mkdir(parents=True, exist_ok=True)
    schemas = sample_schemas()
    written = []
    for layer, sql in render_ddl(project, schemas).items():
        p = out_dir / f"{layer}.sql"
        p.write_text(sql)
        written.append(p)
    for layer, text in render_definitions(schemas).items():
        p = schema_dir / f"{layer}.json"
        p.write_text(text)
        written.append(p)
    return written


def load_commands(data_root: Path, snapshot_date: date, project: str = DEFAULT_PROJECT,
                  layers=("bronze", "silver", "gold")) -> list[list[str]]:
    """``bq load`` commands for one snapshot's partitions and the cumulative tables.

    Per-snapshot tables replace only that date's partition (``table$YYYYMMDD``),
    so reloading a snapshot is idempotent. History and gold tables are replaced whole.
    """
    data_root = Path(data_root)
    snap, decorator = snapshot_date.isoformat(), snapshot_date.strftime("%Y%m%d")
    base = ["bq", f"--project_id={project}", f"--location={LOCATION}", "load",
            "--source_format=PARQUET", "--replace"]
    cmds = []

    def add(layer, table, path, partition):
        if path.exists():
            target = f"{project}:{DATASETS[layer]}.{table}" + (f"${decorator}" if partition else "")
            cmds.append(base + [target, str(path)])

    if "bronze" in layers:
        for s in SOURCES:
            add("bronze", s.table, data_root / "bronze" / s.table / snap / "data.parquet", True)
    if "silver" in layers:
        for t in SILVER_PER_SNAPSHOT:
            add("silver", t, data_root / "silver" / t / snap / "data.parquet", True)
        for t in SILVER_CUMULATIVE:
            add("silver", t, data_root / "silver" / f"{t}.parquet", False)
    if "gold" in layers:
        for t in GOLD_TABLES:
            add("gold", t, data_root / "gold" / f"{t}.parquet", False)
    return cmds


def apply_ddl(ddl_dir: Path, project: str = DEFAULT_PROJECT, execute: bool = False,
              layers=tuple(DATASETS)) -> None:
    for layer in layers:
        path = Path(ddl_dir) / f"{layer}.sql"
        cmd = ["bq", f"--project_id={project}", f"--location={LOCATION}", "query", "--use_legacy_sql=false"]
        print(shlex.join(cmd) + " < " + shlex.quote(str(path)))
        if execute:
            with open(path) as fh:
                subprocess.run(cmd, stdin=fh, check=True)


def dataset_commands(project: str = DEFAULT_PROJECT, create: bool = False) -> list[list[str]]:
    cmds = []
    for layer, ds in DATASETS.items():
        desc = DATASET_DESCRIPTIONS[layer]
        if create:
            cmds.append(["bq", f"--location={LOCATION}", "mk", "--dataset", "--description", desc, f"{project}:{ds}"])
        else:
            cmds.append(["bq", "update", "--description", desc, f"{project}:{ds}"])
    return cmds


def public_access_commands(project: str = DEFAULT_PROJECT, revoke: bool = False) -> list[list[str]]:
    """GRANT (or REVOKE) public read on silver and gold only, by BigQuery DCL."""
    verb, prep = ("REVOKE", "FROM") if revoke else ("GRANT", "TO")
    cmds = []
    for layer in PUBLIC_LAYERS:
        assert layer != "bronze"
        sql = f'{verb} `{PUBLIC_ROLE}` ON SCHEMA `{project}.{DATASETS[layer]}` {prep} "{PUBLIC_MEMBER}"'
        cmds.append(["bq", f"--project_id={project}", f"--location={LOCATION}", "query",
                     "--use_legacy_sql=false", sql])
    return cmds


# -- schema sync: apply only what differs between the repo's definitions and BigQuery ----------

def load_definitions(schema_dir: Path) -> dict[str, dict[str, dict]]:
    return {layer: json.loads((Path(schema_dir) / f"{layer}.json").read_text()) for layer in DATASETS}


def table_delta(want: dict, live: dict | None) -> dict:
    """What it takes to bring one live table to the repo's definition.

    ``live`` is the table resource from ``bq show --format=json``, or None if the
    table does not exist. Columns are only ever added or described, never dropped
    or retyped: those are reported for a person to decide.
    """
    if live is None:
        return {"create": True}
    live_fields = {f["name"]: f for f in live.get("schema", {}).get("fields", [])}
    want_names = [f["name"] for f in want["fields"]]
    delta = {
        "add": [f["name"] for f in want["fields"] if f["name"] not in live_fields],
        "describe": [f["name"] for f in want["fields"]
                     if f["name"] in live_fields and live_fields[f["name"]].get("description", "") != f["description"]],
        "retype": [f"{f['name']}: {live_fields[f['name']]['type']} -> {f['type']}" for f in want["fields"]
                   if f["name"] in live_fields and live_fields[f["name"]]["type"] != f["type"]],
        "unexpected": [n for n in live_fields if n not in want_names],
        "table_description": live.get("description", "") != want["description"],
    }
    return {k: v for k, v in delta.items() if v}


def merged_schema(want: dict, live: dict) -> list[dict]:
    """Live columns first, as they are, with the repo's descriptions; new columns appended."""
    by_name = {f["name"]: f for f in want["fields"]}
    out = []
    for f in live["schema"]["fields"]:
        f = dict(f)
        if f["name"] in by_name:
            f["description"] = by_name[f["name"]]["description"]
        out.append(f)
    live_names = {f["name"] for f in out}
    out += [dict(f) for f in want["fields"] if f["name"] not in live_names]
    return out


def _bq_show(project: str, dataset: str, table: str) -> dict | None:
    r = subprocess.run(["bq", f"--project_id={project}", "show", "--format=json", f"{project}:{dataset}.{table}"],
                       capture_output=True, text=True, check=False)
    if r.returncode != 0:
        if "Not found" in (r.stdout + r.stderr):
            return None
        raise RuntimeError(f"bq show {dataset}.{table} failed: {(r.stderr or r.stdout).strip()}")
    return json.loads(r.stdout)


def sync(schema_dir: Path, ddl_dir: Path, project: str = DEFAULT_PROJECT, execute: bool = False,
         layers=tuple(DATASETS), show=_bq_show) -> dict:
    """Compare every table with the repo's definition and apply only the differences.

    Reads live tables with ``bq show`` (read-only) and prints each delta. With
    ``execute`` it creates missing tables from ``ddl/*.sql`` and updates the rest
    with ``bq update``: new nullable columns, column and table descriptions.
    Columns that would need dropping or retyping are reported and left alone.
    """
    defs = load_definitions(schema_dir)
    report: dict[str, dict] = {}
    missing_layers = set()
    with tempfile.TemporaryDirectory() as tmp:
        for layer in layers:
            for table, want in defs[layer].items():
                live = show(project, DATASETS[layer], table)
                delta = table_delta(want, live)
                if not delta:
                    continue
                name = f"{DATASETS[layer]}.{table}"
                report[name] = delta
                print(f"{name}: " + "; ".join(f"{k} {v if v is not True else ''}".strip() for k, v in delta.items()))
                if delta.get("create"):
                    missing_layers.add(layer)
                    continue
                cmds = []
                if delta.keys() & {"add", "describe"}:
                    path = Path(tmp) / f"{name}.json"
                    path.write_text(json.dumps(merged_schema(want, live), indent=2))
                    cmds.append(["bq", f"--project_id={project}", "update", f"{project}:{name}", str(path)])
                if delta.get("table_description"):
                    cmds.append(["bq", f"--project_id={project}", "update", "--description", want["description"],
                                 f"{project}:{name}"])
                run(cmds, execute=execute)
        for layer in sorted(missing_layers):
            # CREATE TABLE IF NOT EXISTS: tables that already exist are left as they are.
            apply_ddl(ddl_dir, project, execute=execute, layers=(layer,))
    if not report:
        print("BigQuery matches the repo's definitions; nothing to do.")
    return report


def run(cmds: list[list[str]], execute: bool = False) -> None:
    for cmd in cmds:
        print(shlex.join(cmd))
        if execute:
            subprocess.run(cmd, check=True)
