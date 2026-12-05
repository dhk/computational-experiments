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

    rn = sub.add_parser("render", help="write the tower map viewer and its data into a folder")
    rn.add_argument("--snapshot-date", type=date.fromisoformat, help="default: the latest snapshot")
    rn.add_argument("--source", choices=("parquet", "bigquery", "demo"), default="parquet",
                    help="gold Parquet under --data (default), the BigQuery gold dataset, or synthetic data")
    rn.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    rn.add_argument("--dataset", default="fcc_asr")
    rn.add_argument("--out", type=Path, help="default: <data>/site")
    rn.add_argument("--serve", type=int, metavar="PORT", nargs="?", const=8001,
                    help="serve the folder over HTTP afterwards (default port 8001)")

    pb = sub.add_parser("publish", help="render the map from real data and push it to GitHub Pages "
                        "(the gh-pages branch); prints the push unless --execute")
    pb.add_argument("--snapshot-date", type=date.fromisoformat, help="default: the latest snapshot")
    pb.add_argument("--source", choices=("parquet", "bigquery"), default="parquet")
    pb.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    pb.add_argument("--dataset", default="fcc_asr")
    pb.add_argument("--domain", default="fccasr.dhk.io",
                    help="custom domain for the Pages site, written to CNAME (default fccasr.dhk.io); '' for none")
    pb.add_argument("--execute", action="store_true", help="push to gh-pages; without it, build and print only")

    vw = sub.add_parser("views", help="print (or with --execute run) the BigQuery map views for Data Studio")
    vw.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    vw.add_argument("--dataset", default="fcc_asr")
    vw.add_argument("--execute", action="store_true")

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
    elif args.cmd == "render":
        from .render import site
        out = args.out or args.data / "site"
        towers, beams = _render_data(args)
        for p in site.write_site(out, towers, beams):
            print(p)
        print(f"{towers['meta']['count']} structures, {len(beams['ant']['az'])} antennas, "
              f"{len(beams['path']['lat0'])} microwave paths")
        if args.serve:
            site.serve(out, args.serve)
    elif args.cmd == "publish":
        _publish(args)
    elif args.cmd == "views":
        from .render import views
        bigquery.run(views.view_commands(args.project, args.dataset), execute=args.execute)
    elif args.cmd == "bq-public":
        bigquery.run(bigquery.public_access_commands(args.project, revoke=args.revoke), execute=args.execute)


if __name__ == "__main__":
    main()


def _render_data(args) -> tuple[dict, dict]:
    """The towers and beams payloads for ``render`` and ``publish``."""
    from .render import data as rdata
    from .render import demo
    if args.source == "demo":
        towers = rdata.pack_towers(demo.towers(), demo.DEMO_SNAPSHOT, "synthetic sample", synthetic=True)
        return towers, demo.beams(towers)
    if args.source == "parquet":
        tbl = rdata.towers_from_parquet(args.data / "gold", args.snapshot_date)
        where = "ASR gold Parquet"  # no local path: this label is published with the data
    else:
        tbl = rdata.towers_from_bigquery(args.project, args.dataset, args.snapshot_date)
        where = f"BigQuery {args.project}.{args.dataset}"
    snap = args.snapshot_date or (max(tbl.column("snapshot_date").to_pylist())
                                  if "snapshot_date" in tbl.column_names else None)
    towers = rdata.pack_towers(tbl, snap, where)
    return towers, rdata.empty_beams()


def _publish(args) -> None:
    from .render import publish, site
    towers, beams = _render_data(args)
    if towers["meta"].get("synthetic"):
        raise SystemExit("refusing to publish synthetic data")
    domain = args.domain or None
    canonical = f"https://{domain}/" if domain else "https://dhk.github.io/computational-experiments/"
    site_dir, pages_dir = args.data / "site", args.data / "pages"
    site.write_site(site_dir, towers, beams, canonical=canonical)
    files = publish.build_pages(site_dir, pages_dir, domain)
    for name, size in files:
        print(f"{size / 1048576:10.1f} MB  {name}")
    print(f"{towers['meta']['count']} structures, {len(beams['ant']['az'])} antennas, "
          f"{len(beams['path']['lat0'])} microwave paths, snapshot {towers['meta']['snapshot_date']}")
    errors, warnings = publish.check_sizes(files)
    for w in warnings:
        print("warning:", w)
    if errors:
        raise SystemExit("not publishing: " + "; ".join(errors))
    repo = Path(__file__).resolve().parents[4]
    publish.push(pages_dir, repo, f"Publish the tower map, FCC snapshot {towers['meta']['snapshot_date']}",
                 execute=args.execute)

