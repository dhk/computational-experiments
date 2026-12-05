"""BigQuery commands, printed for the owner to run. This module never runs them.

Datasets: ``banking_bronze`` (private), ``banking_silver`` and ``banking`` (to be
made public only on the owner's decision; design note, decisions 3 and 4).
Per-snapshot tables are loaded into their ``snapshot_date`` partition with
``--replace``, so reloading a snapshot is idempotent; cumulative and gold tables
are replaced whole. *Unverified until the first real load:* that ``bq load`` with
a partition decorator creates the partitioned table on first use.
"""

from __future__ import annotations

import shlex
from datetime import date
from pathlib import Path

from .gold import GOLD_TABLES
from .schema import BRONZE_TABLES
from .silver import HISTORY_FILE

DEFAULT_PROJECT = "computational-experiments"
LOCATION = "US"
DATASETS = {"bronze": "banking_bronze", "silver": "banking_silver", "gold": "banking"}
PUBLIC_LAYERS = ("silver", "gold")
PUBLIC_MEMBER = "specialGroup:allAuthenticatedUsers"
PUBLIC_ROLE = "roles/bigquery.dataViewer"
LICENCE_URL = "https://creativecommons.org/licenses/by/4.0/"
CREDIT = ("Dave Holmes-Kinsella (github.com/dhk/computational-experiments), from the Federal Reserve's "
          "National Information Center (FFIEC) structure data")
_PUBLIC_NOTE = (f" Licensed CC BY 4.0 ({LICENCE_URL}). Credit: {CREDIT}. The licence covers this derived "
                "dataset; the Federal Reserve does not endorse it.")
DATASET_DESCRIPTIONS = {
    "bronze": "NIC bulk files as delivered, every column as text, with file and line lineage (bronze). Private.",
    "silver": "NIC entities, relationships and structure events, typed and decoded, with entity history "
              "(SCD Type 2) (silver). No phone, fax or email; street addresses only for banks and branches."
              + _PUBLIC_NOTE,
    "gold": "U.S. bank entities and ownership with history: star schema (gold)." + _PUBLIC_NOTE,
}
SILVER_PER_SNAPSHOT = ("entity", "relationship", "transformation", "rejects")
SILVER_CUMULATIVE = (HISTORY_FILE.removesuffix(".parquet"),)


def dataset_commands(project: str = DEFAULT_PROJECT) -> list[list[str]]:
    return [["bq", f"--location={LOCATION}", "mk", "--dataset", "--description", DATASET_DESCRIPTIONS[layer],
             f"{project}:{ds}"] for layer, ds in DATASETS.items()]


def load_commands(data_root: Path, snapshot_date: date, project: str = DEFAULT_PROJECT,
                  layers=("bronze", "silver", "gold")) -> list[list[str]]:
    root = Path(data_root)
    snap, decorator = snapshot_date.isoformat(), snapshot_date.strftime("%Y%m%d")
    base = ["bq", f"--project_id={project}", f"--location={LOCATION}", "load", "--source_format=PARQUET",
            "--replace"]
    cmds = []

    def add(layer: str, table: str, path: Path, partitioned: bool) -> None:
        if not path.exists():
            return
        target = f"{project}:{DATASETS[layer]}.{table}"
        if partitioned:
            cmds.append(base + ["--time_partitioning_field=snapshot_date", "--time_partitioning_type=DAY",
                                f"{target}${decorator}", str(path)])
        else:
            cmds.append(base + [target, str(path)])

    if "bronze" in layers:
        for t in BRONZE_TABLES:
            add("bronze", t, root / "bronze" / t / f"{snap}.parquet", True)
    if "silver" in layers:
        for t in SILVER_PER_SNAPSHOT:
            add("silver", t, root / "silver" / t / f"{snap}.parquet", True)
        for t in SILVER_CUMULATIVE:
            add("silver", t, root / "silver" / f"{t}.parquet", False)
    if "gold" in layers:
        for t in GOLD_TABLES:
            add("gold", t, root / "gold" / f"{t}.parquet", False)
    return cmds


def public_access_commands(project: str = DEFAULT_PROJECT) -> list[list[str]]:
    """GRANT public read on silver and gold only. For the owner, after decision 4; bronze never."""
    cmds = []
    for layer in PUBLIC_LAYERS:
        assert layer != "bronze"
        sql = f'GRANT `{PUBLIC_ROLE}` ON SCHEMA `{project}.{DATASETS[layer]}` TO "{PUBLIC_MEMBER}"'
        cmds.append(["bq", f"--project_id={project}", f"--location={LOCATION}", "query",
                     "--use_legacy_sql=false", sql])
    return cmds


def render(cmds: list[list[str]]) -> str:
    return "\n".join(shlex.join(c) for c in cmds)
