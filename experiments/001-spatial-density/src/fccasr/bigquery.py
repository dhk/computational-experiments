"""BigQuery DDL and load commands.

The DDL is generated from the Parquet schemas the pipeline actually writes
(built from the synthetic sample), so the tables and the files cannot drift.
Nothing here talks to Google Cloud unless ``execute=True`` is passed. The
dataset and public-access commands are printed for the owner to run; public
read is only ever offered on silver and gold, never on bronze, which holds
contact details (see bigquery/README.md).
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

from . import columns
from .gold import GOLD_TABLES
from .schema import all_tables

EXPERIMENT_DIR = Path(__file__).resolve().parents[2]
SCHEMA_DIR = EXPERIMENT_DIR / "bigquery" / "schema"
DICTIONARY = EXPERIMENT_DIR / "docs" / "data-dictionary.md"

DEFAULT_PROJECT = "computational-experiments"
LOCATION = "US"
# ASR and ULS share these three datasets (ULS tables are prefixed uls_). They were
# fcc_asr_bronze, fcc_asr_silver and fcc_asr until December 2026; see
# bigquery/migrations/2026-12-06-rename-datasets.py for the one-off copy.
DATASETS = {"bronze": "fcc_wireless_bronze", "silver": "fcc_wireless_silver", "gold": "fcc_wireless"}
GOLD_DATASET = DATASETS["gold"]
LEGACY_DATASETS = {"bronze": "fcc_asr_bronze", "silver": "fcc_asr_silver", "gold": "fcc_asr"}
PUBLIC_LAYERS = ("silver", "gold")  # bronze holds contact details and stays private
PUBLIC_MEMBER = "specialGroup:allAuthenticatedUsers"  # any Google account; queries bill the reader
PUBLIC_ROLE = "roles/bigquery.dataViewer"
LICENCE_URL = "https://creativecommons.org/licenses/by/4.0/"
CREDIT = ("Dave Holmes-Kinsella (github.com/dhk/computational-experiments), from the Federal "
          "Communications Commission Antenna Structure Registration and Universal Licensing System "
          "public access files")
_PUBLIC_NOTE = (f" Licensed CC BY 4.0 ({LICENCE_URL}). Credit: {CREDIT}. The FCC source data is a "
                "U.S. Government work in the public domain; the licence covers this derived dataset.")
DATASET_DESCRIPTIONS = {
    "bronze": ("FCC ASR and ULS raw files, every record type and field as delivered (bronze). Private: "
               "includes owners' and licensees' contact details, which are not published."),
    "silver": "FCC ASR and ULS typed tables (ULS tables prefixed uls_) and SCD Type 2 ownership and "
              "status history (silver), without contact details." + _PUBLIC_NOTE,
    "gold": "FCC towers and microwave links: ASR and ULS star schema (gold, ULS tables prefixed uls_), "
            "without contact details." + _PUBLIC_NOTE,
}
SILVER_PER_SNAPSHOT = [t for t, _, _ in all_tables()] + ["registration", "rejects"]
SILVER_CUMULATIVE = ["owner_history_scd2", "status_history_scd2"]

DESCRIPTIONS = {
    "registration": "One current registration per registration number per snapshot, with one representative point.",
    "rejects": "Values that failed to parse or failed a range check, per snapshot.",
    "owner_history_scd2": "Ownership history, SCD Type 2. valid_from/valid_to are observation dates; history_source marks backfilled rows.",
    "status_history_scd2": "Registration status history, SCD Type 2.",
    "dim_date": "Calendar dimension.",
    "dim_structure": "Current structure attributes (SCD Type 1).",
    "dim_owner": "Ownership dimension (SCD Type 2), without contact details.",
    "dim_status": "Status dimension (SCD Type 2) with code descriptions.",
    "fact_registration_snapshot": "One row per registration per weekly snapshot: the point corpus as of each date.",
    "fact_registration_change": "Inserts, deletes, relocations, status and owner changes between consecutive snapshots.",
}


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


def _partition(layer: str, table: str, schema: pa.Schema) -> str:
    names = schema.names
    clauses = []
    if "snapshot_date" in names and table not in ("dim_structure",):
        clauses.append("PARTITION BY snapshot_date")
    elif "change_date" in names:
        clauses.append("PARTITION BY change_date")
    cluster = [c for c in ("registration_number", "unique_system_identifier", "faa_study_number") if c in names][:1]
    if cluster:
        clauses.append(f"CLUSTER BY {cluster[0]}")
    return "\n".join(clauses)


def table_description(layer: str, table: str) -> str:
    desc = DESCRIPTIONS.get(table)
    if desc is None:
        family, rt = table.split("_")
        kind = "As delivered, every field as text" if layer == "bronze" else "Typed"
        desc = f"{kind}: FCC ASR {rt.upper()} records from the {family} file, per snapshot."
    return desc.replace('"', "'")


def _sql_string(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def table_ddl(project: str, layer: str, table: str, schema: pa.Schema) -> str:
    cols = ",\n".join(
        f"  `{f.name}` {bq_type(f.type)} OPTIONS (description = "
        f"{_sql_string(columns.describe(layer, table, f.name))})"
        for f in schema)
    parts = [f"CREATE TABLE IF NOT EXISTS `{project}.{DATASETS[layer]}.{table}` (\n{cols}\n)"]
    if p := _partition(layer, table, schema):
        parts.append(p)
    parts.append(f'OPTIONS (description = "{table_description(layer, table)}");')
    return "\n".join(parts)


_LEGACY_TYPES = {"INT64": "INTEGER", "FLOAT64": "FLOAT", "BOOL": "BOOLEAN"}


def table_schema_json(layer: str, table: str, schema: pa.Schema) -> list[dict]:
    """The table's schema in ``bq`` JSON form, with every column's description."""
    return [{"name": f.name, "type": _LEGACY_TYPES.get(bq_type(f.type), bq_type(f.type)),
             "mode": "NULLABLE", "description": columns.describe(layer, table, f.name)}
            for f in schema]


def render_dictionary(schemas) -> str:
    """docs/data-dictionary.md: every table and column, from the same descriptions."""
    out = ["# Data dictionary", "",
           "Generated by `uv run fccasr ddl` from `bigquery/columns.yml`; do not edit by hand. "
           "The same descriptions are on the columns in BigQuery.", ""]
    for layer, tables in schemas.items():
        out += [f"## {layer.capitalize()} (`{DATASETS[layer]}`)", ""]
        for t, schema in sorted(tables.items()):
            out += [f"### {t}", "", table_description(layer, t), "",
                    "| Column | Type | Description |", "|---|---|---|"]
            for f in schema:
                d = columns.describe(layer, t, f.name).replace("|", "\\|")
                out.append(f"| `{f.name}` | {bq_type(f.type)} | {d} |")
            out.append("")
    return "\n".join(out)


def sample_schemas() -> dict[str, dict[str, pa.Schema]]:
    """Build the synthetic sample and read the schema of every output table."""
    from . import pipeline, sample

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "data"
        sample.write_sample(root / "raw")
        pipeline.rebuild(root)
        out: dict[str, dict[str, pa.Schema]] = {"bronze": {}, "silver": {}, "gold": {}}
        def latest(layer: str, t: str) -> Path:
            # Applications appear only in the first sample snapshot.
            return sorted((root / layer / t).glob("*/data.parquet"))[-1]

        for t, _, _ in all_tables():
            out["bronze"][t] = pq.read_schema(latest("bronze", t))
        for t in SILVER_PER_SNAPSHOT:
            out["silver"][t] = pq.read_schema(latest("silver", t))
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
    header = ("-- Generated by `fccasr ddl`; do not edit by hand.\n"
              "-- Creates tables only. Datasets and access are created separately (bigquery/README.md).\n")
    return {
        layer: header + "\n\n".join(table_ddl(project, layer, t, s) for t, s in sorted(tables.items())) + "\n"
        for layer, tables in schemas.items()
    }


def write_ddl(out_dir: Path, project: str = DEFAULT_PROJECT, schema_dir: Path = SCHEMA_DIR,
              dictionary: Path = DICTIONARY) -> list[Path]:
    """Write the DDL, one bq schema file per table, and the data dictionary."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    schemas = sample_schemas()
    written = []
    for layer, sql in render_ddl(project, schemas).items():
        p = out_dir / f"{layer}.sql"
        p.write_text(sql)
        written.append(p)
    for layer, tables in schemas.items():
        (Path(schema_dir) / layer).mkdir(parents=True, exist_ok=True)
        for t, schema in tables.items():
            p = Path(schema_dir) / layer / f"{t}.json"
            p.write_text(json.dumps(table_schema_json(layer, t, schema), indent=2) + "\n")
            written.append(p)
    Path(dictionary).parent.mkdir(parents=True, exist_ok=True)
    Path(dictionary).write_text(render_dictionary(schemas) + "\n")
    written.append(Path(dictionary))
    return written


def layer_tables(layer: str) -> list[str]:
    if layer == "bronze":
        return [t for t, _, _ in all_tables()]
    if layer == "silver":
        return SILVER_PER_SNAPSHOT + SILVER_CUMULATIVE
    return list(GOLD_TABLES)


def describe_command(layer: str, table: str, project: str = DEFAULT_PROJECT,
                     schema_dir: Path = SCHEMA_DIR) -> list[str]:
    """``bq update`` that sets a table's description and every column description.

    One metadata update per table, which keeps within BigQuery's limit of five
    table metadata updates per ten seconds (https://cloud.google.com/bigquery/quotas).
    The schema file must list every column of the live table with its type.
    """
    return ["bq", f"--project_id={project}", "update", "--description",
            table_description(layer, table), f"--schema={Path(schema_dir) / layer / f'{table}.json'}",
            f"{project}:{DATASETS[layer]}.{table}"]


def describe_commands(project: str = DEFAULT_PROJECT, layers=("bronze", "silver", "gold"),
                      schema_dir: Path = SCHEMA_DIR) -> list[list[str]]:
    return [describe_command(layer, t, project, schema_dir) for layer in layers for t in layer_tables(layer)]


def load_commands(data_root: Path, snapshot_date: date, project: str = DEFAULT_PROJECT,
                  layers=("bronze", "silver", "gold")) -> list[list[str]]:
    """``bq load`` commands for one snapshot's partitions and the cumulative tables.

    Per-snapshot tables replace only that date's partition (``table$YYYYMMDD``),
    so reloading a snapshot is idempotent; the table's schema, with its column
    descriptions, is kept. Cumulative tables are replaced whole, and each such
    load is followed by a ``bq update`` that restores the descriptions.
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
            if not partition:
                # Replacing a whole table takes the schema from the Parquet file,
                # which carries no descriptions, so put them back.
                cmds.append(describe_command(layer, table, project))

    if "bronze" in layers:
        for t, _, _ in all_tables():
            add("bronze", t, data_root / "bronze" / t / snap / "data.parquet", True)
    if "silver" in layers:
        for t in SILVER_PER_SNAPSHOT:
            add("silver", t, data_root / "silver" / t / snap / "data.parquet", True)
        for t in SILVER_CUMULATIVE:
            add("silver", t, data_root / "silver" / f"{t}.parquet", False)
    if "gold" in layers:
        for t in GOLD_TABLES:
            add("gold", t, data_root / "gold" / f"{t}.parquet", False)
    return cmds


def apply_ddl(ddl_dir: Path, project: str = DEFAULT_PROJECT, execute: bool = False) -> None:
    """Run each layer's DDL file as one BigQuery script (``bq query`` reading stdin)."""
    for layer in DATASETS:
        path = Path(ddl_dir) / f"{layer}.sql"
        cmd = ["bq", f"--project_id={project}", f"--location={LOCATION}", "query",
               "--use_legacy_sql=false"]
        print(shlex.join(cmd) + " < " + shlex.quote(str(path)))
        if execute:
            with open(path) as fh:
                subprocess.run(cmd, stdin=fh, check=True)


def dataset_commands(project: str = DEFAULT_PROJECT, create: bool = False) -> list[list[str]]:
    """``bq mk`` (create) or ``bq update`` (set the description, with its licence note).

    Each is followed by an ``ALTER SCHEMA`` that clears the dataset's default table and
    partition expiration, so no table created in it later inherits one (issue #60).
    """
    cmds = []
    for layer, ds in DATASETS.items():
        desc = DATASET_DESCRIPTIONS[layer]
        if create:
            cmds.append(["bq", f"--location={LOCATION}", "mk", "--dataset", "--description", desc,
                         f"{project}:{ds}"])
        else:
            cmds.append(["bq", "update", "--description", desc, f"{project}:{ds}"])
        cmds.append(_query_command(project, _clear_schema_sql(project, ds, DATASET_EXPIRY_OPTIONS)))
    return cmds


# Retention (issue #60). These datasets are the history, so nothing in them expires:
# no table expiration, no partition expiration, and no dataset default for either.
# The rename copy carried a 60-day partition expiration from the old datasets
# (https://cloud.google.com/bigquery/docs/managing-partitioned-tables#set_the_partition_expiration).
TABLE_EXPIRY_OPTIONS = ("partition_expiration_days", "expiration_timestamp")
DATASET_EXPIRY_OPTIONS = ("default_partition_expiration_days", "default_table_expiration_days")


def _query_command(project: str, sql: str) -> list[str]:
    return ["bq", f"--project_id={project}", f"--location={LOCATION}", "query", "--use_legacy_sql=false", sql]


def _clear_schema_sql(project: str, dataset: str, options) -> str:
    sets = ", ".join(f"{o} = NULL" for o in options)
    return f"ALTER SCHEMA `{project}.{dataset}` SET OPTIONS ({sets})"


def expiry_query(project: str = DEFAULT_PROJECT, datasets=None) -> str:
    """One read-only query listing every expiration set on the datasets or their tables.

    Reads ``INFORMATION_SCHEMA.TABLE_OPTIONS`` per dataset and ``SCHEMATA_OPTIONS`` for
    the dataset defaults (https://cloud.google.com/bigquery/docs/information-schema-table-options).
    A dataset row has an empty ``table_name``.
    """
    datasets = list(datasets or DATASETS.values())
    tbl = ", ".join(f"'{o}'" for o in TABLE_EXPIRY_OPTIONS)
    dso = ", ".join(f"'{o}'" for o in DATASET_EXPIRY_OPTIONS)
    names = ", ".join(f"'{d}'" for d in datasets)
    parts = [f"SELECT table_schema AS dataset, table_name, option_name, option_value "
             f"FROM `{project}.{d}.INFORMATION_SCHEMA.TABLE_OPTIONS` WHERE option_name IN ({tbl})"
             for d in datasets]
    parts.append(f"SELECT schema_name AS dataset, '' AS table_name, option_name, option_value "
                 f"FROM `{project}.region-{LOCATION.lower()}.INFORMATION_SCHEMA.SCHEMATA_OPTIONS` "
                 f"WHERE schema_name IN ({names}) AND option_name IN ({dso})")
    return "\nUNION ALL\n".join(parts) + "\nORDER BY dataset, table_name, option_name"


def clear_expiry_sql(project: str, rows: list[dict]) -> list[str]:
    """``ALTER ... SET OPTIONS (... = NULL)`` for each table or dataset that has an expiration.

    Setting the option to NULL removes it, so the partitions and the table never expire.
    """
    by_target: dict[tuple[str, str], list[str]] = {}
    for r in rows:
        key = (r["dataset"], r.get("table_name") or "")
        if r["option_name"] not in by_target.setdefault(key, []):
            by_target[key].append(r["option_name"])
    out = []
    for (ds, table), opts in sorted(by_target.items()):
        if table:
            sets = ", ".join(f"{o} = NULL" for o in opts)
            out.append(f"ALTER TABLE `{project}.{ds}.{table}` SET OPTIONS ({sets})")
        else:
            out.append(_clear_schema_sql(project, ds, opts))
    return out


def query_expiry(project: str = DEFAULT_PROJECT, datasets=None) -> list[dict]:
    """Run ``expiry_query`` (a read). Needs the bq CLI and access to the project."""
    cmd = ["bq", f"--project_id={project}", f"--location={LOCATION}", "--format=json", "query",
           "--use_legacy_sql=false", "--max_rows=100000", expiry_query(project, datasets)]
    out = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
    return json.loads(out or "[]") or []


def retention(project: str = DEFAULT_PROJECT, datasets=None, execute: bool = False,
              check: bool = False, query=query_expiry, runner=subprocess.run) -> int:
    """Report, and with ``execute`` clear, every expiration on the datasets and their tables.

    Returns 0 when nothing expires (after clearing, re-read to confirm) or on a dry run,
    1 when something still expires.
    ``check`` only reports and fails if anything is set, for use after a load.
    """
    datasets = list(datasets or DATASETS.values())
    rows = query(project, datasets)
    if not rows:
        print(f"retention ok: no table, partition or default expiration on {', '.join(datasets)}")
        return 0
    for r in rows:
        where = f"{r['dataset']}.{r['table_name']}" if r.get("table_name") else f"{r['dataset']} (dataset default)"
        print(f"EXPIRES: {where}: {r['option_name']} = {r['option_value']}")
    stmts = clear_expiry_sql(project, rows)
    if check:
        print(f"{len(rows)} expiration(s) set; clear them with `fccasr retention --execute`")
        return 1
    for s in stmts:
        print(shlex.join(_query_command(project, s)))
        if execute:
            runner(_query_command(project, s), check=True)
    if not execute:
        print(f"dry run: {len(stmts)} statement(s) printed, nothing changed; add --execute to run them")
        return 0
    left = query(project, datasets)
    if left:
        print(f"still set after clearing: {left}")
        return 1
    print(f"retention ok: cleared {len(stmts)}; nothing in {', '.join(datasets)} expires")
    return 0


# Legacy datasets (issue #68). fcc_asr* hold the pre-rename copy, which disagrees with
# the release (ULS names not blanked, no coordinate or azimuth fixes). They must not be
# readable by the public or look current. Deleting them is a separate decision.
LEGACY_DESCRIPTION = ("SUPERSEDED, do not use: an old, unmaintained copy of FCC ASR and ULS data. "
                      "The current datasets are {current}. Kept temporarily, private, and due to be deleted.")
PUBLIC_ACCESS_ENTRIES = {("specialGroup", "allAuthenticatedUsers"), ("iamMember", "allUsers"),
                         ("specialGroup", "allUsers")}


def public_entries(access: list[dict]) -> list[dict]:
    """The entries of a dataset's access list that let anyone read it."""
    return [e for e in access or [] if any(e.get(k) == v for k, v in PUBLIC_ACCESS_ENTRIES)]


def legacy_description(project: str, layer: str) -> str:
    return LEGACY_DESCRIPTION.format(current=f"{project}.{DATASETS[layer]}")


def legacy_commands(project: str = DEFAULT_PROJECT) -> list[list[str]]:
    """``bq update`` that marks each legacy dataset superseded. Changes no data or access."""
    return [["bq", "update", "--description", legacy_description(project, layer), f"{project}:{ds}"]
            for layer, ds in LEGACY_DATASETS.items()]


def show_dataset(project: str, dataset: str) -> dict | None:
    r = subprocess.run(["bq", "--format=json", "show", f"{project}:{dataset}"],
                       capture_output=True, text=True, check=False)
    return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None


def legacy(project: str = DEFAULT_PROJECT, execute: bool = False, show=show_dataset,
           runner=subprocess.run) -> int:
    """Print (or with ``execute`` run) the superseded descriptions, then check access.

    Returns 1 if any legacy dataset is still publicly readable; the fix for that is
    ``REVOKE`` on that dataset, which this never runs for you.
    """
    for cmd in legacy_commands(project):
        print(shlex.join(cmd))
        if execute:
            runner(cmd, check=True)
    bad = 0
    for ds in LEGACY_DATASETS.values():
        meta = show(project, ds)
        if meta is None:
            print(f"{ds}: not found (already deleted?)")
            continue
        pub = public_entries(meta.get("access", []))
        desc = meta.get("description", "")
        state = "PUBLIC: " + ", ".join(json.dumps(e) for e in pub) if pub else "private"
        print(f"{ds}: {state}; description: {desc[:70]}")
        bad += bool(pub)
    if not execute:
        print("dry run: descriptions printed, nothing changed; add --execute to set them")
    return 1 if bad else 0


def public_access_commands(project: str = DEFAULT_PROJECT, revoke: bool = False) -> list[list[str]]:
    """GRANT (or REVOKE) public read on the silver and gold datasets only.

    Uses BigQuery's data control language, which accepts
    ``specialGroup:allAuthenticatedUsers`` (BigQuery DCL reference,
    https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/data-control-language).
    """
    verb, prep = ("REVOKE", "FROM") if revoke else ("GRANT", "TO")
    cmds = []
    for layer in PUBLIC_LAYERS:
        assert layer != "bronze"
        sql = f'{verb} `{PUBLIC_ROLE}` ON SCHEMA `{project}.{DATASETS[layer]}` {prep} "{PUBLIC_MEMBER}"'
        cmds.append(["bq", f"--project_id={project}", f"--location={LOCATION}", "query",
                     "--use_legacy_sql=false", sql])
    return cmds


def run(cmds: list[list[str]], execute: bool = False) -> None:
    for cmd in cmds:
        print(shlex.join(cmd))
        if execute:
            subprocess.run(cmd, check=True)
