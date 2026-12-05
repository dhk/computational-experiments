"""Command line: ``uv run fccasr <command>`` (or ``python -m fccasr <command>``)."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from . import acquire, bigquery, pipeline, sample

HERE = Path(__file__).resolve().parents[2]  # experiments/001-spatial-density
DEFAULT_DATA = HERE / "data"


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="fccasr", description=__doc__)
    ap.add_argument("--data", type=Path, default=DEFAULT_DATA, help="data root (default: %(default)s)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("acquire", help="download the complete FCC ASR zips into raw/<date>/")
    a.add_argument("--snapshot-date", type=date.fromisoformat)
    a.add_argument("--families", default="reg,app,det")
    a.add_argument("--via", choices=("auto", "curl", "python"), default="auto",
                   help="downloader: curl if installed (default), or Python's urllib")

    r = sub.add_parser("register", help="write a manifest for zips already placed in raw/<date>/")
    r.add_argument("snapshot_date", type=date.fromisoformat)

    for name, help_ in (("build", "build bronze, silver and gold for one snapshot"),
                        ("rebuild", "rebuild every layer from all raw snapshots, oldest first")):
        b = sub.add_parser(name, help=help_)
        if name == "build":
            b.add_argument("snapshot_date", type=date.fromisoformat)
        b.add_argument("--suppressions", type=Path, default=HERE / "data" / "suppressions.csv")
        b.add_argument("--no-backfill", action="store_true", help="skip ownership backfill from applications")

    sub.add_parser("sample", help="write the synthetic sample snapshots into raw/")

    d = sub.add_parser("ddl", help="regenerate bigquery/ddl/*.sql, bigquery/schema/ and "
                       "docs/data-dictionary.md from the pipeline and bigquery/columns.yml")
    d.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    d.add_argument("--out", type=Path, default=HERE / "bigquery" / "ddl")
    d.add_argument("--apply", action="store_true", help="print (or with --execute run) the bq commands")
    d.add_argument("--execute", action="store_true")

    de = sub.add_parser("describe", help="print (or with --execute run) bq update commands that set "
                        "every table and column description on existing tables")
    de.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    de.add_argument("--layers", default="bronze,silver,gold")
    de.add_argument("--execute", action="store_true")

    l = sub.add_parser("bq-load", help="print (or with --execute run) bq load commands for a snapshot")
    l.add_argument("snapshot_date", type=date.fromisoformat)
    l.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    l.add_argument("--layers", default="bronze,silver,gold")
    l.add_argument("--execute", action="store_true")

    ds = sub.add_parser("datasets", help="print (or with --execute run) bq commands that set each "
                        "dataset's description and licence note; --create makes the datasets")
    ds.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    ds.add_argument("--create", action="store_true")
    ds.add_argument("--execute", action="store_true")

    pa_ = sub.add_parser("bq-public", help="print (or with --execute run) the grants that make silver "
                         "and gold readable by any Google account; bronze is never included")
    pa_.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    pa_.add_argument("--revoke", action="store_true", help="remove public read instead")
    pa_.add_argument("--execute", action="store_true")

    args = ap.parse_args(argv)
    if args.cmd == "acquire":
        print(acquire.acquire(args.data / "raw", snapshot_date=args.snapshot_date,
                              families=tuple(args.families.split(",")), via=args.via))
    elif args.cmd == "register":
        print(acquire.register_local(args.data / "raw" / args.snapshot_date.isoformat(), args.snapshot_date))
    elif args.cmd in ("build", "rebuild"):
        opts = dict(suppressions=args.suppressions, backfill=not args.no_backfill)
        if args.cmd == "build":
            out = pipeline.build_snapshot(args.data, args.snapshot_date, **opts)
        else:
            out = pipeline.rebuild(args.data, **opts)
        print(json.dumps(out, indent=2, default=str))
    elif args.cmd == "sample":
        for p in sample.write_sample(args.data / "raw"):
            print(p)
    elif args.cmd == "ddl":
        if args.apply:
            bigquery.apply_ddl(args.out, args.project, execute=args.execute)
        else:
            for p in bigquery.write_ddl(args.out, args.project):
                print(p)
    elif args.cmd == "describe":
        bigquery.run(bigquery.describe_commands(args.project, tuple(args.layers.split(","))),
                     execute=args.execute)
    elif args.cmd == "bq-load":
        cmds = bigquery.load_commands(args.data, args.snapshot_date, args.project,
                                      tuple(args.layers.split(",")))
        bigquery.run(cmds, execute=args.execute)
    elif args.cmd == "datasets":
        bigquery.run(bigquery.dataset_commands(args.project, create=args.create), execute=args.execute)
    elif args.cmd == "bq-public":
        bigquery.run(bigquery.public_access_commands(args.project, revoke=args.revoke), execute=args.execute)


if __name__ == "__main__":
    main()
