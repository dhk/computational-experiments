"""Command line: ``bankdata register|sample|build|rebuild|bq``."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from . import bigquery, pipeline, sample
from .acquire import register

DEFAULT_ROOT = Path(__file__).resolve().parents[2] / "data"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="bankdata", description="NIC bank entities and ownership: bronze, silver, gold.")
    ap.add_argument("--data", type=Path, default=DEFAULT_ROOT, help="data root (default: experiment's data/)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("register", help="record the five NIC zips saved in data/raw/<date>/")
    r.add_argument("snapshot_date", type=date.fromisoformat)
    sub.add_parser("sample", help="write the two synthetic snapshots into data/raw/")
    b = sub.add_parser("build", help="build one registered snapshot (bronze, silver, gold)")
    b.add_argument("snapshot_date", type=date.fromisoformat)
    sub.add_parser("rebuild", help="rebuild every layer from all registered snapshots")
    q = sub.add_parser("bq", help="print BigQuery commands (never runs them)")
    q.add_argument("what", choices=["datasets", "load", "public"])
    q.add_argument("--snapshot", type=date.fromisoformat)
    q.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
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
    elif a.cmd == "bq":
        if a.what == "datasets":
            print(bigquery.render(bigquery.dataset_commands(a.project)))
        elif a.what == "public":
            print("# Run only after the owner decides to make silver and gold public.")
            print(bigquery.render(bigquery.public_access_commands(a.project)))
        else:
            snap = a.snapshot or pipeline.raw_snapshots(a.data)[-1]
            print(bigquery.render(bigquery.load_commands(a.data, snap, a.project)))
