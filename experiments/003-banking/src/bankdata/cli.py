"""Command line: ``uv run bankdata <command>`` (or ``python -m bankdata <command>``).

Every BigQuery command prints what it would run; nothing touches Google Cloud
without ``--execute``.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from . import bigquery, pipeline, sample
from .acquire import register

HERE = Path(__file__).resolve().parents[2]  # experiments/003-banking
DEFAULT_ROOT = HERE / "data"
SCHEMA_DIR = HERE / "bigquery" / "schemas"
DDL_DIR = HERE / "bigquery" / "ddl"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="bankdata", description="NIC bank entities and ownership: bronze, silver, gold.")
    ap.add_argument("--data", type=Path, default=DEFAULT_ROOT, help="data root (default: experiment's data/)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("register", help="record the five NIC files saved in data/raw/<date>/")
    r.add_argument("snapshot_date", type=date.fromisoformat)
    sub.add_parser("sample", help="write the two synthetic snapshots into data/raw/")
    b = sub.add_parser("build", help="build one registered snapshot (bronze, silver, gold)")
    b.add_argument("snapshot_date", type=date.fromisoformat)
    sub.add_parser("rebuild", help="rebuild every layer from all registered snapshots")

    d = sub.add_parser("ddl", help="regenerate bigquery/ddl/*.sql and bigquery/schemas/*.json")
    d.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    d.add_argument("--out", type=Path, default=DDL_DIR)
    d.add_argument("--apply", action="store_true", help="print (or with --execute run) the bq commands")
    d.add_argument("--execute", action="store_true")

    l = sub.add_parser("bq-load", help="print (or with --execute run) bq load commands for a snapshot")
    l.add_argument("snapshot_date", type=date.fromisoformat)
    l.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    l.add_argument("--layers", default="bronze,silver,gold")
    l.add_argument("--execute", action="store_true")

    sy = sub.add_parser("bq-sync", help="compare every BigQuery table with the repo's definitions and print "
                        "(or with --execute apply) only the differences: missing tables, new columns, descriptions")
    sy.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    sy.add_argument("--layers", default="bronze,silver,gold")
    sy.add_argument("--execute", action="store_true")

    ds = sub.add_parser("datasets", help="print (or with --execute run) bq commands that set each dataset's "
                        "description and licence note; --create makes the datasets")
    ds.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    ds.add_argument("--create", action="store_true")
    ds.add_argument("--execute", action="store_true")

    pa_ = sub.add_parser("bq-public", help="print (or with --execute run) the grants that make silver and gold "
                         "readable by any Google account; bronze is never included")
    pa_.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    pa_.add_argument("--revoke", action="store_true")
    pa_.add_argument("--execute", action="store_true")
    a = ap.parse_args(argv)

    if a.cmd == "register":
        print(register(a.data / "raw" / a.snapshot_date.isoformat(), a.snapshot_date))
    elif a.cmd == "sample":
        for p in sample.write_samples(a.data):
            print(p)
    elif a.cmd == "build":
        rep = pipeline.build_snapshot(a.data, a.snapshot_date)
        print(json.dumps({k: rep[k] for k in ("snapshot_date", "silver", "gold")}, indent=2, default=str))
    elif a.cmd == "rebuild":
        reps = pipeline.rebuild(a.data)
        print(json.dumps(reps[-1].get("gold"), indent=2, default=str))
    elif a.cmd == "ddl":
        if a.apply:
            bigquery.apply_ddl(a.out, a.project, execute=a.execute)
        else:
            for p in bigquery.write_ddl(a.out, a.project):
                print(p)
    elif a.cmd == "bq-load":
        layers = tuple(a.layers.split(","))
        cmds = bigquery.load_commands(a.data, a.snapshot_date, a.project, layers)
        if not cmds:
            raise SystemExit(f"nothing built for {a.snapshot_date} under {a.data}: run register and build first")
        bigquery.run(cmds, execute=a.execute)
        if a.execute:
            # A load with --replace can reset a table's schema, so put the definitions back.
            bigquery.sync(SCHEMA_DIR, DDL_DIR, a.project, execute=True, layers=layers)
        else:
            print("# with --execute, bq-sync then reapplies column descriptions to the loaded tables")
    elif a.cmd == "bq-sync":
        bigquery.sync(SCHEMA_DIR, DDL_DIR, a.project, execute=a.execute, layers=tuple(a.layers.split(",")))
    elif a.cmd == "datasets":
        bigquery.run(bigquery.dataset_commands(a.project, create=a.create), execute=a.execute)
    elif a.cmd == "bq-public":
        bigquery.run(bigquery.public_access_commands(a.project, revoke=a.revoke), execute=a.execute)


if __name__ == "__main__":
    main()
