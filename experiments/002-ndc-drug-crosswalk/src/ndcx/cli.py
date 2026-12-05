"""Command line: ``uv run ndcx <command>`` (or ``python -m ndcx <command>``)."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from . import acquire, bigquery, pipeline, sample

HERE = Path(__file__).resolve().parents[2]  # experiments/002-ndc-drug-crosswalk
DEFAULT_DATA = HERE / "data"


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="ndcx", description=__doc__)
    ap.add_argument("--data", type=Path, default=DEFAULT_DATA, help="data root (default: %(default)s)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("acquire", help="download the FDA NDC zips and RxNorm prescribable release into raw/<date>/")
    a.add_argument("--snapshot-date", type=date.fromisoformat)
    a.add_argument("--via", choices=("auto", "curl", "python"), default="auto")

    r = sub.add_parser("register", help="add files placed by hand in raw/<date>/ to its manifest")
    r.add_argument("snapshot_date", type=date.fromisoformat)

    b = sub.add_parser("build", help="build bronze, silver and gold for one snapshot")
    b.add_argument("snapshot_date", type=date.fromisoformat)
    sub.add_parser("rebuild", help="rebuild every layer from all raw snapshots, oldest first")
    sub.add_parser("sample", help="write the made-up sample snapshots into raw/")

    d = sub.add_parser("ddl", help="regenerate bigquery/ddl/*.sql")
    d.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    d.add_argument("--out", type=Path, default=HERE / "bigquery" / "ddl")
    d.add_argument("--apply", action="store_true", help="print (or with --execute run) the bq commands")
    d.add_argument("--execute", action="store_true")

    l = sub.add_parser("bq-load", help="print (or with --execute run) bq load commands for a snapshot")
    l.add_argument("snapshot_date", type=date.fromisoformat)
    l.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    l.add_argument("--layers", default="bronze,silver,gold")
    l.add_argument("--execute", action="store_true")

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

    args = ap.parse_args(argv)
    if args.cmd == "acquire":
        print(acquire.acquire(args.data / "raw", snapshot_date=args.snapshot_date, via=args.via))
    elif args.cmd == "register":
        m = acquire.register_local(args.data / "raw" / args.snapshot_date.isoformat(), args.snapshot_date)
        print(json.dumps(m, indent=2))
    elif args.cmd == "build":
        print(json.dumps(pipeline.build_snapshot(args.data, args.snapshot_date), indent=2, default=str))
    elif args.cmd == "rebuild":
        print(json.dumps(pipeline.rebuild(args.data), indent=2, default=str))
    elif args.cmd == "sample":
        for p in sample.write_sample(args.data / "raw"):
            print(p)
    elif args.cmd == "ddl":
        if args.apply:
            bigquery.apply_ddl(args.out, args.project, execute=args.execute)
        else:
            for p in bigquery.write_ddl(args.out, args.project):
                print(p)
    elif args.cmd == "bq-load":
        bigquery.run(bigquery.load_commands(args.data, args.snapshot_date, args.project,
                                            tuple(args.layers.split(","))), execute=args.execute)
    elif args.cmd == "datasets":
        bigquery.run(bigquery.dataset_commands(args.project, create=args.create), execute=args.execute)
    elif args.cmd == "bq-public":
        bigquery.run(bigquery.public_access_commands(args.project, revoke=args.revoke), execute=args.execute)


if __name__ == "__main__":
    main()
