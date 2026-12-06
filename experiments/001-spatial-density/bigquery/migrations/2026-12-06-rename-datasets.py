"""One-off: copy Experiment 001's BigQuery tables to the renamed datasets.

The three datasets held both FCC sources (ASR and ULS) under ASR-only names, so they
move from fcc_asr_bronze, fcc_asr_silver and fcc_asr to the names in
``fccasr.bigquery.DATASETS``. BigQuery cannot rename a dataset ("You cannot change the
name of an existing dataset", https://docs.cloud.google.com/bigquery/docs/managing-datasets),
so every table is copied with a same-region copy job, which BigQuery does not charge for
(https://cloud.google.com/bigquery/pricing, "Free operations"). Copies keep the schema,
column descriptions and partitioning. Views cannot be copied, so after the copies the
script recreates the map views in the new gold dataset with the same SQL as
``fccasr views --beams`` and ``fccasr density-bq`` (view only, from the copied table).

The old datasets are only read, never changed or deleted. Run from the experiment folder:

    uv run python bigquery/migrations/2026-12-06-rename-datasets.py            # dry run: list and print
    uv run python bigquery/migrations/2026-12-06-rename-datasets.py --execute  # copy every table
    uv run python bigquery/migrations/2026-12-06-rename-datasets.py --check    # compare old and new

Create the new datasets first with ``fccasr datasets --create --execute``. Do not run
``fccasr ddl --apply`` on them before copying: the copy brings the tables.

A copy also brings each table's partition expiration, and the old datasets had a 60-day
one (issue #60). After any copy, run ``uv run fccasr retention --execute``; ``--check``
here reports a copied table that still expires.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys

from fccasr.bigquery import DATASETS, DEFAULT_PROJECT, LEGACY_DATASETS, LOCATION
from fccasr.density import export
from fccasr.render import views as map_views

KNOWN_VIEWS = {"v_tower_map", "v_beam_wedge", "v_microwave_path", "v_grid_cells"}


def bq_json(args: list[str]):
    out = subprocess.run(["bq", "--format=json", *args], check=True, capture_output=True, text=True).stdout
    return json.loads(out or "null")


def list_objects(project: str, dataset: str) -> list[dict]:
    return bq_json(["ls", "--max_results=100000", f"{project}:{dataset}"]) or []


def split_objects(objects: list[dict]) -> tuple[list[str], list[str]]:
    """Table ids to copy, and view ids to recreate. Anything else is reported, not copied."""
    tables, views = [], []
    for o in objects:
        tid = o["tableReference"]["tableId"]
        (tables if o.get("type") == "TABLE" else views).append(tid)
    return sorted(tables), sorted(views)


def copy_command(project: str, old: str, new: str, table: str) -> list[str]:
    return ["bq", f"--project_id={project}", f"--location={LOCATION}", "cp", "-f",
            f"{project}:{old}.{table}", f"{project}:{new}.{table}"]


def dataset_exists(project: str, dataset: str) -> bool:
    return subprocess.run(["bq", "show", "--format=none", f"{project}:{dataset}"],
                          capture_output=True, check=False).returncode == 0


def plan(project: str) -> tuple[list[list[str]], list[str]]:
    cmds, notes = [], []
    for layer, old in LEGACY_DATASETS.items():
        new = DATASETS[layer]
        if not dataset_exists(project, new):
            sys.exit(f"{project}:{new} does not exist yet: run `uv run fccasr datasets --create --execute` first")
        tables, views = split_objects(list_objects(project, old))
        notes.append(f"{old} -> {new}: {len(tables)} tables to copy, views to recreate: {', '.join(views) or 'none'}")
        unknown = set(views) - KNOWN_VIEWS
        if unknown:
            notes.append(f"  WARNING: {old} has objects no fccasr command recreates: {', '.join(sorted(unknown))}")
        cmds += [copy_command(project, old, new, t) for t in tables]
        cmds += view_commands(project, new, views)
    return cmds, notes


def view_commands(project: str, new: str, views: list[str]) -> list[list[str]]:
    """Recreate, in the new dataset, the views the old one had (they read the copied tables)."""
    cmds = []
    if {"v_tower_map", "v_beam_wedge", "v_microwave_path"} & set(views):
        cmds += map_views.view_commands(project, new, beams=bool({"v_beam_wedge", "v_microwave_path"} & set(views)))
    if export.VIEW in views:
        cmds.append(export.bq_commands("unused.parquet", project, new)[2])  # the view only, not the reload
    return cmds


def compare(old_meta: dict, new_meta: dict | None) -> str | None:
    """None if the copy matches, else what differs."""
    if new_meta is None:
        return "missing in new dataset"
    problems = []
    for key in ("numRows", "type"):
        if str(old_meta.get(key)) != str(new_meta.get(key)):
            problems.append(f"{key} {old_meta.get(key)} vs {new_meta.get(key)}")
    described = lambda m: sum(1 for f in (m.get("schema") or {}).get("fields", []) if f.get("description"))
    if described(old_meta) != described(new_meta):
        problems.append(f"described columns {described(old_meta)} vs {described(new_meta)}")
    if expires := expiry(new_meta):
        problems.append(f"new table expires ({expires}): run `fccasr retention --execute`")
    return "; ".join(problems) or None


def expiry(meta: dict) -> str | None:
    """The partition or table expiration a ``bq show`` result carries, if any."""
    found = []
    if ms := (meta.get("timePartitioning") or {}).get("expirationMs"):
        found.append(f"partitions after {int(ms) // 86_400_000} days")
    if meta.get("expirationTime"):
        found.append("table expiration set")
    return ", ".join(found) or None


def check(project: str) -> int:
    bad = 0
    for layer, old in LEGACY_DATASETS.items():
        new = DATASETS[layer]
        old_ids = {o["tableReference"]["tableId"]: o.get("type") for o in list_objects(project, old)}
        new_ids = {o["tableReference"]["tableId"] for o in list_objects(project, new)}
        for tid, kind in sorted(old_ids.items()):
            if kind != "TABLE":
                status = "ok (view)" if tid in new_ids else "MISSING VIEW: recreate it"
                bad += tid not in new_ids
            else:
                old_meta = bq_json(["show", f"{project}:{old}.{tid}"])
                new_meta = bq_json(["show", f"{project}:{new}.{tid}"]) if tid in new_ids else None
                diff = compare(old_meta, new_meta)
                status = f"ok ({int(old_meta.get('numRows', 0)):,} rows)" if diff is None else f"MISMATCH: {diff}"
                bad += diff is not None
            print(f"{new}.{tid}: {status}")
    print("all tables and views match" if not bad else f"{bad} problem(s)")
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--project", default=DEFAULT_PROJECT)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--execute", action="store_true", help="run the copies")
    mode.add_argument("--check", action="store_true", help="compare old and new, change nothing")
    a = ap.parse_args()
    if a.check:
        return check(a.project)
    cmds, notes = plan(a.project)
    print("\n".join(notes))
    for cmd in cmds:
        print(shlex.join(cmd))
        if a.execute:
            subprocess.run(cmd, check=True)
    if not a.execute:
        print(f"dry run: {len(cmds)} copies printed, nothing changed; add --execute to run them")
    return 0


if __name__ == "__main__":
    sys.exit(main())
