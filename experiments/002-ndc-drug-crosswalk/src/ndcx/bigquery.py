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
from .release_text import CHANGELOG_URL
from .gold import GOLD_TABLES
from .silver import HISTORIES
from .sources import SOURCES

DEFAULT_PROJECT = "computational-experiments"
SCHEMA_DIR = Path(__file__).resolve().parents[2] / "bigquery" / "schemas"
LOCATION = "US"
DATASETS = {"bronze": "ndc_bronze", "silver": "ndc_silver", "gold": "ndc"}
PUBLIC_LAYERS = ("silver", "gold")  # bronze keeps CPT rows and stays private
PUBLIC_MEMBER = "specialGroup:allAuthenticatedUsers"  # any Google account; queries bill the reader
PUBLIC_ROLE = "roles/bigquery.dataViewer"
LICENCE_URL = "https://creativecommons.org/licenses/by/4.0/"
CREDIT = ("Dave Holmes-Kinsella (github.com/dhk/computational-experiments), from U.S. Food and Drug "
          "Administration, National Library of Medicine, Centers for Medicare & Medicaid Services and U.S. "
          "Department of Veterans Affairs (MED-RT) and CDC National Center for Health Statistics (ICD-10-CM) "
          "public data, the Human Disease Ontology (CC0) and the Mondo Disease Ontology (CC BY 4.0, Monarch "
          "Initiative)")
NLM_STATEMENT = ("This product uses publicly available data courtesy of the U.S. National Library of Medicine "
                 "(NLM), National Institutes of Health, Department of Health and Human Services; NLM is not "
                 "responsible for the product and does not endorse or recommend this or any other product.")
CAVEATS = ("Not endorsed by FDA or CMS. An NDC listing does not denote FDA approval or Medicare or Medicaid "
           "coverage. Medicaid utilisation cells under 11 are suppressed by CMS and stay null. CPT-coded "
           "rows are withheld. MED-RT may_treat and may_prevent links are VA reference links between ingredients "
           "and conditions, not FDA-approved indications. ICD-10-CM is NCHS's U.S. clinical modification of the "
           "World Health Organization's ICD-10; condition to ICD-10-CM links come from DOID and Mondo "
           "cross-references, not from MED-RT, CMS or a coding authority, and are not billing guidance.")
_PUBLIC_NOTE = (f" Licensed CC BY 4.0 ({LICENCE_URL}). Credit: {CREDIT}. {NLM_STATEMENT} {CAVEATS} The source "
                "data are U.S. Government works; the licence covers this derived dataset. "
                f"What changed in each snapshot: {CHANGELOG_URL}")
DATASET_DESCRIPTIONS = {
    "bronze": ("NDC drug crosswalk raw files, every source file and field as delivered (bronze). Private: "
               "includes CPT-coded rows from CMS ASP files, which are not published."),
    "silver": "NDC drug crosswalk typed tables, rejects and SCD Type 2 histories (silver)." + _PUBLIC_NOTE,
    "gold": "NDC drug crosswalk star schema (gold): packages, products, labelers, substances, classes, "
            "RxNorm, HCPCS, NADAC prices, ASP limits, Medicaid utilisation and MED-RT conditions with MeSH descriptors "
            "and ICD-10-CM codes." + _PUBLIC_NOTE,
}
SILVER_PER_SNAPSHOT = (
    "product", "product_substance", "product_pharm_class", "product_route", "package", "labeler", "nsde",
    "package_status", "rxnorm_concept", "ndc_rxcui", "rxnorm_relationship", "medrt_indication", "mesh_concept_descriptor",
    "disease_xref", "disease_isa", "icd10cm_code", "condition_icd10cm", "nadac",
    "asp_payment_limit", "asp_ndc_hcpcs", "mdrp_product", "sdud", "rejects",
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
    "medrt_indication": ("VA MED-RT may_treat and may_prevent links from an RxNorm ingredient to a MeSH condition "
                         "(reference links, not FDA-approved indications)."),
    "mesh_concept_descriptor": ("NLM MeSH: each concept (M...) and the descriptor (D...) it rolls up to, from descriptor "
                                "records and supplementary records' headings. Courtesy of the U.S. National Library of "
                                "Medicine; MeSH year in mesh_year."),
    "disease_xref": ("MeSH and ICD-10-CM cross-references of Human Disease Ontology (DOID, CC0) and Mondo Disease "
                     "Ontology (CC BY 4.0) terms, with Mondo's equivalence mark; one row per term and code."),
    "disease_isa": "is_a links between DOID and Mondo terms, child to parent, used to find a term's nearest coded ancestor.",
    "icd10cm_code": ("CDC NCHS ICD-10-CM chapters, blocks, categories, subcategories and codes with titles and billable "
                     "flag, from the order file and tabular list of one fiscal year's release."),
    "condition_icd10cm": ("MED-RT condition (MeSH) to ICD-10-CM through DOID and Mondo, one row per condition, "
                          "ontology term, code and match type, with how the two ontologies compare."),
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
    "dim_condition": ("MeSH conditions that VA MED-RT links to at least one RxNorm ingredient, with the MeSH "
                      "descriptor (D...) each rolls up to in the current MeSH."),
    "bridge_condition_descriptor": ("MED-RT condition (MeSH concept) to every MeSH descriptor it rolls up to in the "
                                    "current MeSH; is_primary marks the one used in dim_condition."),
    "dim_icd10cm": ("ICD-10-CM chapters, blocks, categories, subcategories and codes (CDC NCHS), latest titles, "
                    "with the first and last fiscal year each was listed. ICD-10-CM is NCHS's clinical modification "
                    "of WHO's ICD-10."),
    "bridge_condition_icd10cm": ("MED-RT condition to ICD-10-CM code through the DOID and Mondo cross-references, "
                                 "SCD Type 2: one row per condition, ontology term, code and match type, both "
                                 "ontologies kept, with agreement between them. Not billing guidance."),
    "bridge_ingredient_condition": ("RxNorm ingredient to MeSH condition (VA MED-RT may_treat or may_prevent), "
                                    "SCD Type 2 validity. Reference links, not FDA-approved indications."),
    "bridge_ndc_ingredient": ("Current package to its RxNorm ingredients (IN, PIN, MIN), walked down RxNorm's "
                              "ingredient relationships from the package's current RxCUIs."),
    "fact_package_snapshot": "One row per package per weekly snapshot, with as-of keys and the NADAC price in effect.",
    "fact_package_change": "New, discontinued, excluded, reactivated and removed packages; labeler renames; class and RxCUI changes.",
    "fact_nadac_price": "NADAC per unit per ndc11 per effective date (latest as-of date wins).",
    "fact_asp_payment_limit": "ASP payment limit per HCPCS Level II code per quarter.",
    "fact_medicaid_utilisation": "Medicaid units, prescriptions and spend per ndc11, state, quarter and utilisation type; suppressed cells null.",
    "dim_snapshot": ("Every snapshot the pipeline built, with its role (pre_baseline, baseline or week) and the "
                     "source families it fetched; the calendar of the weekly change report."),
    "fact_source_load": "Every source file each snapshot read, with its SHA-256, size, URL and server dates.",
    "fact_medicaid_load": ("Every load of a Medicaid utilisation quarter: row count, content hash and whether it was "
                           "the first load, a refresh with changed content or unchanged."),
    "ndc_wide": "One current row per package with product, labeler, substances, classes, RxCUIs, HCPCS and NADAC flattened.",
}

# Views in gold that spare a reader the SCD Type 2 filter: view name -> (source table, WHERE).
_SCD2_GOLD = ("bridge_condition_icd10cm", "bridge_ingredient_condition", "bridge_ndc_hcpcs", "bridge_ndc_rxcui", "bridge_product_pharm_class",
              "bridge_product_substance",
              "dim_hcpcs", "dim_labeler", "dim_medicaid_rebate", "dim_package", "dim_product", "dim_rxnorm_concept")
CURRENT_VIEWS = {f"{t}_current": t for t in (*_SCD2_GOLD, "fact_package_snapshot")}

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


def view_columns(view: str, gold: dict | None = None) -> list[dict]:
    """The view's columns, each with the source column's description.

    ``gold`` is the gold layer's table definitions; by default the checked-in ones.
    """
    gold = gold or json.loads((SCHEMA_DIR / "gold.json").read_text())
    source = CURRENT_VIEWS[view]
    drop = () if source == "fact_package_snapshot" else ("valid_to", "is_current")
    return [{"name": f["name"], "description": f["description"].replace('"', "'")}
            for f in gold[source]["fields"] if f["name"] not in drop]


def view_query(project: str, view: str, gold: dict | None = None) -> str:
    # Columns are named, not `*`: the view's column list must match them one for one.
    source = CURRENT_VIEWS[view]
    src = f"`{project}.{DATASETS['gold']}.{source}`"
    cols = ", ".join(f"`{c['name']}`" for c in view_columns(view, gold))
    if source == "fact_package_snapshot":
        return f"SELECT {cols}\nFROM {src}\nWHERE snapshot_date = (SELECT MAX(snapshot_date) FROM {src})"
    return f"SELECT {cols}\nFROM {src}\nWHERE is_current"


def view_description(view: str) -> str:
    source = CURRENT_VIEWS[view]
    if source == "fact_package_snapshot":
        return f"The latest snapshot only of {source}: one row per package."
    return f"Current versions only of {source}; query {source} for history."


def view_ddl(project: str, view: str, gold: dict | None = None) -> str:
    cols = ",\n".join(f'  `{c["name"]}` OPTIONS (description = "{_sql_str(c["description"])}")'
                      for c in view_columns(view, gold))
    return (f"CREATE OR REPLACE VIEW `{project}.{DATASETS['gold']}.{view}` (\n{cols}\n)\n"
            f'OPTIONS (description = "{_sql_str(view_description(view))}")\n'
            f"AS\n{view_query(project, view, gold)};")


def render_view_ddl(project: str = DEFAULT_PROJECT, gold: dict | None = None) -> str:
    header = "-- Generated by `ndcx ddl`; do not edit by hand.\n-- Views over the gold tables; bq-sync applies them.\n"
    return header + "\n\n".join(view_ddl(project, v, gold) for v in sorted(CURRENT_VIEWS)) + "\n"


def view_delta(project: str, view: str, live: dict | None, gold: dict | None = None) -> dict:
    """What it takes to bring one live view to the repo's definition."""
    if live is None:
        return {"create": True}
    if "view" not in live:
        return {"unexpected": ["a table with this view's name"]}
    have = {f["name"]: f.get("description", "") for f in live.get("schema", {}).get("fields", [])}
    delta = {"query": live["view"].get("query", "").strip().rstrip(";") != view_query(project, view, gold),
             "describe": [c["name"] for c in view_columns(view, gold) if have.get(c["name"]) != c["description"]],
             "table_description": live.get("description", "") != view_description(view)}
    return {k: v for k, v in delta.items() if v}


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
    p = out_dir / "gold_views.sql"
    p.write_text(render_view_ddl(project, {t: table_definition("gold", t, s) for t, s in schemas["gold"].items()}))
    written.append(p)
    for layer, text in render_definitions(schemas).items():
        p = schema_dir / f"{layer}.json"
        p.write_text(text)
        written.append(p)
    return written


def load_commands(data_root: Path, snapshot_date: date, project: str = DEFAULT_PROJECT,
                  layers=("bronze", "silver", "gold"), partitions_only: bool = False) -> list[list[str]]:
    """``bq load`` commands for one snapshot's partitions and the cumulative tables.

    Per-snapshot tables replace only that date's partition (``table$YYYYMMDD``),
    so reloading a snapshot is idempotent. History and gold tables are replaced whole.
    With ``partitions_only`` (an earlier snapshot, for ``--all-snapshots``), only the partitions.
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
        for t in SILVER_CUMULATIVE if not partitions_only else ():
            add("silver", t, data_root / "silver" / f"{t}.parquet", False)
    if "gold" in layers and not partitions_only:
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
    """``bq mk`` (create) or ``bq update`` (description), each followed by an ``ALTER SCHEMA``
    that clears the dataset's default table and partition expiration, so no table made in it
    later inherits one (Experiment 001's issue #60)."""
    cmds = []
    for layer, ds in DATASETS.items():
        desc = DATASET_DESCRIPTIONS[layer]
        if create:
            cmds.append(["bq", f"--location={LOCATION}", "mk", "--dataset", "--description", desc, f"{project}:{ds}"])
        else:
            cmds.append(["bq", "update", "--description", desc, f"{project}:{ds}"])
        cmds.append(_query_command(project, _clear_schema_sql(project, ds, DATASET_EXPIRY_OPTIONS)))
    return cmds


# -- retention: nothing in these datasets expires (Experiment 001, issue #60) ------------------
# A dataset made while the project was in BigQuery's sandbox gets 60-day defaults, and its
# tables and partitions inherit them. These datasets are the history, so nothing may expire.
TABLE_EXPIRY_OPTIONS = ("partition_expiration_days", "expiration_timestamp")
DATASET_EXPIRY_OPTIONS = ("default_partition_expiration_days", "default_table_expiration_days")


def _query_command(project: str, sql: str) -> list[str]:
    return ["bq", f"--project_id={project}", f"--location={LOCATION}", "query", "--use_legacy_sql=false", sql]


def _clear_schema_sql(project: str, dataset: str, options) -> str:
    sets = ", ".join(f"{o} = NULL" for o in options)
    return f"ALTER SCHEMA `{project}.{dataset}` SET OPTIONS ({sets})"


def expiry_query(project: str = DEFAULT_PROJECT, datasets=None) -> str:
    """One read-only query listing every expiration on the datasets or their tables.

    ``INFORMATION_SCHEMA.TABLE_OPTIONS`` per dataset, and ``SCHEMATA_OPTIONS`` for the
    dataset defaults (a dataset row has an empty ``table_name``).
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
    """``ALTER ... SET OPTIONS (... = NULL)`` for each table or dataset that has an expiration."""
    by_target: dict[tuple[str, str], list[str]] = {}
    for r in rows:
        key = (r["dataset"], r.get("table_name") or "")
        if r["option_name"] not in by_target.setdefault(key, []):
            by_target[key].append(r["option_name"])
    out = []
    for (ds, table), opts in sorted(by_target.items()):
        if table:
            out.append(f"ALTER TABLE `{project}.{ds}.{table}` SET OPTIONS ("
                       + ", ".join(f"{o} = NULL" for o in opts) + ")")
        else:
            out.append(_clear_schema_sql(project, ds, opts))
    return out


def bq_query_json(project: str, sql: str) -> list[dict]:
    """Run one read-only query and return its rows. Needs the bq CLI and access to the project."""
    cmd = ["bq", f"--project_id={project}", f"--location={LOCATION}", "--format=json", "query",
           "--use_legacy_sql=false", "--max_rows=100000", sql]
    out = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
    return json.loads(out or "[]") or []


def retention(project: str = DEFAULT_PROJECT, execute: bool = False, check: bool = False,
              query=bq_query_json, runner=subprocess.run) -> int:
    """Report, and with ``execute`` clear, every expiration on the three datasets and their tables.

    Returns 0 when nothing expires, or on a dry run; 1 when something still expires.
    ``check`` only reports, and fails if anything is set.
    """
    datasets = list(DATASETS.values())
    rows = query(project, expiry_query(project, datasets))
    if not rows:
        print(f"retention ok: no table, partition or default expiration on {', '.join(datasets)}")
        return 0
    for r in rows:
        where = f"{r['dataset']}.{r['table_name']}" if r.get("table_name") else f"{r['dataset']} (dataset default)"
        print(f"EXPIRES: {where}: {r['option_name']} = {r['option_value']}")
    if check:
        print(f"{len(rows)} expiration(s) set; clear them with `ndcx retention --execute`")
        return 1
    stmts = clear_expiry_sql(project, rows)
    for sql in stmts:
        print(shlex.join(_query_command(project, sql)))
        if execute:
            runner(_query_command(project, sql), check=True)
    if not execute:
        print(f"dry run: {len(stmts)} statement(s) printed, nothing changed; add --execute to run them")
        return 0
    left = query(project, expiry_query(project, datasets))
    if left:
        print(f"still set after clearing: {left}")
        return 1
    print(f"retention ok: cleared {len(stmts)}; nothing in {', '.join(datasets)} expires")
    return 0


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
    if "gold" in layers:  # after the tables the views read
        for view in sorted(CURRENT_VIEWS):
            delta = view_delta(project, view, show(project, DATASETS["gold"], view), defs["gold"])
            if not delta:
                continue
            name = f"{DATASETS['gold']}.{view}"
            report[name] = delta
            print(f"{name}: view " + "; ".join(f"{k} {v if v is not True else ''}".strip() for k, v in delta.items()))
            if "unexpected" not in delta:  # never replace a table with a view
                run([_query_command(project, view_ddl(project, view, defs["gold"]))], execute=execute)
    if not report:
        print("BigQuery matches the repo's definitions; nothing to do.")
    return report


def run(cmds: list[list[str]], execute: bool = False) -> None:
    for cmd in cmds:
        print(shlex.join(cmd))
        if execute:
            subprocess.run(cmd, check=True)


# -- public-readiness check: run before bq-public grants anything ------------------------------
# One read-only pass that answers "is what's in BigQuery the build we checked, and is it safe
# to open?": row counts match the local build, no CPT code in a public table, bronze is not
# public, nothing expires, and every table matches the repo's definition.

PUBLIC_ACCESS_ENTRIES = {("specialGroup", "allAuthenticatedUsers"), ("specialGroup", "allUsers"),
                         ("iamMember", "allUsers"), ("iamMember", "allAuthenticatedUsers")}


def local_counts(data_root: Path, snapshot_date: date, layers=tuple(DATASETS)) -> dict[str, int | None]:
    """Rows per table in the local build, as loaded by ``bq-load`` for this snapshot.

    Per-snapshot tables count that snapshot's partition (0 when the source was absent);
    cumulative and gold tables count the whole file (None when it is missing).
    """
    data_root, snap = Path(data_root), snapshot_date.isoformat()
    out: dict[str, int | None] = {}

    def rows(path: Path):
        return pq.ParquetFile(path).metadata.num_rows if path.exists() else None

    if "bronze" in layers:
        for s in SOURCES:
            out[f"{DATASETS['bronze']}.{s.table}"] = rows(data_root / "bronze" / s.table / snap / "data.parquet") or 0
    if "silver" in layers:
        for t in SILVER_PER_SNAPSHOT:
            out[f"{DATASETS['silver']}.{t}"] = rows(data_root / "silver" / t / snap / "data.parquet") or 0
        for t in SILVER_CUMULATIVE:
            out[f"{DATASETS['silver']}.{t}"] = rows(data_root / "silver" / f"{t}.parquet")
    if "gold" in layers:
        for t in GOLD_TABLES:
            out[f"{DATASETS['gold']}.{t}"] = rows(data_root / "gold" / f"{t}.parquet")
    return out


def live_rows_query(project: str, layers=tuple(DATASETS)) -> str:
    """Rows in every table BigQuery already has, from each dataset's ``__TABLES__`` (missing tables are simply absent)."""
    return "\nUNION ALL\n".join(
        f"SELECT CONCAT('{DATASETS[layer]}.', table_id) AS table_name, row_count "
        f"FROM `{project}.{DATASETS[layer]}.__TABLES__`" for layer in layers)


def local_problems(data_root: Path, snapshot_date: date, layers=tuple(DATASETS)) -> list[str]:
    """What the local build lacks before anything can be loaded or checked: a finished build of this
    snapshot whose files are unchanged (``pipeline.build_record_problems``), every expected source
    loaded, and silver's history for each expected source."""
    from . import pipeline
    from .silver import history_path
    from .sources import BY_TABLE

    root = Path(data_root)
    problems = [f"build: {m}" for m in pipeline.build_record_problems(root, snapshot_date, layers)]
    problems += [f"source: {m}" for m in pipeline.missing_expected(root / "bronze", snapshot_date)]
    if "silver" in layers:
        for name, (_, _, required) in HISTORIES.items():
            needed = (required,) if isinstance(required, str) else required
            expected = pipeline.EXPECTED_FROM
            due = [expected[BY_TABLE[t].family] for t in needed if BY_TABLE[t].family in expected]
            if due and min(due) <= snapshot_date and not history_path(root / "silver", name).exists():
                problems.append(f"silver: {DATASETS['silver']}.{name}_history is missing, though "
                                f"{', '.join(needed)} is expected by {snapshot_date}")
    if "gold" in layers and not any(p.startswith("build: ") for p in problems):  # else the files may not be gold's
        problems += [f"local build has no {n}: build {snapshot_date} first"
                     for n, v in local_counts(data_root, snapshot_date, ("gold",)).items() if v is None]
    return problems


def load_problems(data_root: Path, snapshot_date: date, project: str = DEFAULT_PROJECT, layers=tuple(DATASETS),
                  *, allow_empty=(), live: bool = True, query=bq_query_json) -> list[str]:
    """Every reason ``bq-load`` should not run. With ``live``, also asks BigQuery how many rows each
    whole-replaced table holds, and refuses to replace rows with an empty local file."""
    problems = local_problems(data_root, snapshot_date, layers)
    if not live:
        return problems
    want = {n: v for n, v in local_counts(data_root, snapshot_date, layers).items() if not _per_snapshot(n)}
    have = {r["table_name"]: int(r["row_count"]) for r in query(project, live_rows_query(project, layers))}
    for name, n in sorted(want.items()):
        if n == 0 and have.get(name, 0) > 0 and name not in allow_empty:
            problems.append(f"empty: local {name} has 0 rows and would replace BigQuery's {have[name]:,} "
                            f"(pass --allow-empty {name} if that is intended)")
    return problems


def older_snapshots(data_root: Path) -> list[date]:
    """Earlier snapshots whose partitions the finished build vouches for (a rebuild's record lists them)."""
    from . import pipeline
    return pipeline.recorded_older_snapshots(Path(data_root))


def older_load_problems(data_root: Path, snapshot_date: date, layers=tuple(DATASETS)) -> list[str]:
    """Why ``bq-load SNAP --all-snapshots`` cannot also reload every earlier snapshot's partitions:
    the record is from a single build, or a partition changed, appeared or went since the rebuild."""
    from . import pipeline
    older = older_snapshots(data_root)
    if not older:
        return [f"build: the finished build of {snapshot_date} lists no earlier snapshots' partitions "
                f"(a single build); run `ndcx rebuild` first"]
    skip = {"bronze", "silver"} - set(layers)  # a partition of a layer not being loaded is no problem here

    def relevant(message: str) -> bool:
        return message.split("/", 1)[0] not in skip

    return [f"build {d}: {m}" for d in older for m in pipeline.older_partition_problems(data_root, d)
            if relevant(m)]


def older_counts_problems(data_root: Path, project: str = DEFAULT_PROJECT, *, query=bq_query_json,
                          out=print) -> list[str]:
    """Row counts of every earlier snapshot's per-snapshot partitions, local against BigQuery."""
    problems, matched, total = [], 0, 0
    for d in older_snapshots(data_root):
        want = {n: v for n, v in local_counts(data_root, d, ("bronze", "silver")).items() if _per_snapshot(n)}
        if not want:
            continue
        live = {r["table_name"]: int(r["row_count"]) for r in query(project, count_query(project, want, d))}
        for name, n in sorted(want.items()):
            total += 1
            if live.get(name, 0) != n:
                problems.append(f"row count {name} at {d}: local {n:,}, BigQuery {live.get(name, 0):,}")
            else:
                matched += 1
    out(f"earlier snapshots: {matched} of {total} partitions match the local build")
    return problems


def _per_snapshot(name: str) -> bool:
    ds, table = name.split(".", 1)
    return ds == DATASETS["bronze"] or (ds == DATASETS["silver"] and table in SILVER_PER_SNAPSHOT)


def count_query(project: str, names, snapshot_date: date) -> str:
    snap = snapshot_date.isoformat()
    parts = []
    for name in sorted(names):
        where = f" WHERE snapshot_date = DATE '{snap}'" if _per_snapshot(name) else ""
        parts.append(f"SELECT '{name}' AS table_name, COUNT(*) AS row_count FROM `{project}.{name}`{where}")
    return "\nUNION ALL\n".join(parts)


def cpt_query(project: str = DEFAULT_PROJECT, definitions=None) -> str:
    """Count CPT-shaped codes in every public table, and CPT rejects that show their value.

    Columns come from the repo's definitions: ``hcpcs_code`` holds one code, ``hcpcs_codes``
    (``ndc_wide``) a '; '-separated list.
    """
    from .silver import CPT_SHAPED

    defs = definitions or load_definitions(Path(__file__).resolve().parents[2] / "bigquery" / "schemas")
    one = CPT_SHAPED
    listed = "(^|; )" + CPT_SHAPED.strip("^$") + "(;|$)"
    parts = []
    for layer in PUBLIC_LAYERS:
        for table, d in sorted(defs[layer].items()):
            names = {f["name"] for f in d["fields"]}
            src = f"`{project}.{DATASETS[layer]}.{table}`"
            if "hcpcs_code" in names:
                parts.append(f"SELECT '{DATASETS[layer]}.{table}' AS table_name, COUNTIF(REGEXP_CONTAINS("
                             f"hcpcs_code, r'{one}')) AS cpt_rows FROM {src}")
            if "hcpcs_codes" in names:
                parts.append(f"SELECT '{DATASETS[layer]}.{table}' AS table_name, COUNTIF(REGEXP_CONTAINS("
                             f"hcpcs_codes, r'{listed}')) AS cpt_rows FROM {src}")
            if table == "rejects":
                parts.append(f"SELECT '{DATASETS[layer]}.{table}' AS table_name, COUNTIF(reason = 'cpt_withheld' "
                             f"AND value IS NOT NULL) AS cpt_rows FROM {src}")
    return "\nUNION ALL\n".join(parts)


def _bq_dataset_access(project: str, dataset: str) -> list[dict]:
    r = subprocess.run(["bq", f"--project_id={project}", "show", "--format=json", f"{project}:{dataset}"],
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout).get("access", [])


def public_entries(access: list[dict]) -> list[dict]:
    """Entries of a dataset's access list that let anyone read it."""
    return [e for e in access or [] if any(e.get(k) == v for k, v in PUBLIC_ACCESS_ENTRIES)]


def public_check(data_root: Path, snapshot_date: date, project: str = DEFAULT_PROJECT, *,
                 query=bq_query_json, show=_bq_show, access=_bq_dataset_access, schema_dir: Path | None = None,
                 out=print, all_snapshots: bool = False) -> list[str]:
    """Every reason silver and gold are not ready to be made public. Reads only; an empty list means ready.
    With ``all_snapshots``, also every earlier snapshot's partitions (after ``bq-load --all-snapshots``)."""
    schema_dir = Path(schema_dir) if schema_dir else Path(__file__).resolve().parents[2] / "bigquery" / "schemas"
    defs = load_definitions(schema_dir)
    problems: list[str] = []

    want = local_counts(data_root, snapshot_date)
    missing = [n for n, v in want.items() if v is None]
    problems += [f"local build has no {n}: build {snapshot_date} before checking" for n in missing]
    # A source never loaded leaves per-snapshot tables at 0 locally and in BigQuery, which would match;
    # and counts from a build of another snapshot, or from files changed since, prove nothing.
    problems += [p for p in local_problems(data_root, snapshot_date)
                 if not p.startswith("local build has no")]
    live = {r["table_name"]: int(r["row_count"])
            for r in query(project, count_query(project, [n for n in want if want[n] is not None], snapshot_date))}
    matched = 0
    for name, n in sorted(want.items()):
        if n is None:
            continue
        if live.get(name) != n:
            problems.append(f"row count {name}: local {n:,}, BigQuery {live.get(name, 'missing')}")
        else:
            matched += 1
    out(f"row counts: {matched} of {len(want)} tables match the local build for {snapshot_date}")
    if all_snapshots:
        problems += older_load_problems(data_root, snapshot_date)
        problems += older_counts_problems(data_root, project, query=query, out=out)

    cpt = [r for r in query(project, cpt_query(project, defs)) if int(r["cpt_rows"])]
    problems += [f"CPT: {r['table_name']} has {int(r['cpt_rows']):,} CPT-shaped code(s)" for r in cpt]
    out("CPT: none in silver or gold" if not cpt else f"CPT: found in {len(cpt)} table(s)")

    bronze_public = public_entries(access(project, DATASETS["bronze"]))
    if bronze_public:
        problems.append(f"{DATASETS['bronze']} is readable by the public: {bronze_public}")
    for layer in PUBLIC_LAYERS:
        state = "already public" if public_entries(access(project, DATASETS[layer])) else "private"
        out(f"access: {DATASETS[layer]} {state}")
    out(f"access: {DATASETS['bronze']} {'PUBLIC' if bronze_public else 'private'}")

    expiring = query(project, expiry_query(project))
    problems += [f"expires: {r['dataset']}.{r.get('table_name') or '(dataset default)'} "
                 f"{r['option_name']} = {r['option_value']}" for r in expiring]
    out("retention: nothing expires" if not expiring else f"retention: {len(expiring)} expiration(s) set")

    drift = []
    for layer, tables in defs.items():
        for table, d in tables.items():
            delta = table_delta(d, show(project, DATASETS[layer], table))
            if delta:
                drift.append(f"definition {DATASETS[layer]}.{table}: {sorted(delta)}")
    for view in sorted(CURRENT_VIEWS):
        delta = view_delta(project, view, show(project, DATASETS["gold"], view), defs["gold"])
        if delta:
            drift.append(f"definition {DATASETS['gold']}.{view}: {sorted(delta)}")
    problems += drift
    out("definitions: every table matches the repo" if not drift else f"definitions: {len(drift)} table(s) differ; run bq-sync")

    out("READY: silver and gold can be made public" if not problems
        else f"NOT READY: {len(problems)} problem(s)")
    for p in problems:
        out(f"  - {p}")
    return problems
