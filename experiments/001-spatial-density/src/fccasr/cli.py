"""Command line: ``uv run fccasr <command>`` (or ``python -m fccasr <command>``)."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from . import acquire, bigquery, pipeline, sample
from .uls import acquire as uls_acquire

HERE = Path(__file__).resolve().parents[2]  # experiments/001-spatial-density
DEFAULT_DATA = HERE / "data"


def _downloaded_at(value: str) -> str:
    try:
        return acquire.parse_downloaded_at(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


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
    r.add_argument("--downloaded-at", metavar="DATE_OR_TIME", type=_downloaded_at,
                    help="when the zips were downloaded: a date (2026-12-04) or an ISO time with an offset; "
                    "recorded as retrieved_at (issue #74)")

    for name, help_ in (("build", "build bronze, silver and gold for one snapshot"),
                        ("rebuild", "rebuild every layer from all raw snapshots, oldest first")):
        b = sub.add_parser(name, help=help_)
        if name == "build":
            b.add_argument("snapshot_date", type=date.fromisoformat)
        b.add_argument("--suppressions", type=Path, default=HERE / "data" / "suppressions.csv")
        b.add_argument("--no-backfill", action="store_true", help="skip ownership backfill from applications")

    sub.add_parser("sample", help="write the synthetic sample snapshots into raw/")
    dl = sub.add_parser("delta", help="count what changed between two consecutive snapshots, from the gold "
                        "change facts (read-only; default: the latest week)")
    dl.add_argument("change_date", nargs="?", type=date.fromisoformat,
                    help="the later snapshot of the pair (default: the latest change date)")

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
    l.add_argument("--no-release-check", action="store_true",
                   help="reload an older snapshot that has no release manifest (the current release is checked by parity)")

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

    rt = sub.add_parser("retention", help="list every table, partition or dataset-default expiration on the "
                        "three datasets and print (or with --execute run) the ALTERs that clear them; "
                        "--check only reports and exits 1 if any is set")
    rt.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    rt_mode = rt.add_mutually_exclusive_group()
    rt_mode.add_argument("--execute", action="store_true")
    rt_mode.add_argument("--check", action="store_true")

    lg = sub.add_parser("legacy", help="print (or with --execute run) the bq updates that mark the old "
                        "fcc_asr* datasets superseded, then check none is publicly readable (exit 1 if one is)")
    lg.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    lg.add_argument("--execute", action="store_true")

    rn = sub.add_parser("render", help="write the tower map viewer and its data into a folder")
    rn.add_argument("--snapshot-date", type=date.fromisoformat, help="default: the latest snapshot")
    rn.add_argument("--uls-snapshot-date", type=date.fromisoformat,
                    help="the licence week drawn; default: the latest on or before the ASR snapshot")
    rn.add_argument("--source", choices=("parquet", "bigquery", "demo"), default="parquet",
                    help="gold Parquet under --data (default), the BigQuery gold dataset, or synthetic data")
    rn.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    rn.add_argument("--dataset", default=bigquery.GOLD_DATASET)
    rn.add_argument("--out", type=Path, help="default: <data>/site")
    rn.add_argument("--serve", type=int, metavar="PORT", nargs="?", const=8001,
                    help="serve the folder over HTTP afterwards (default port 8001)")
    rn.add_argument("--canonical", help="the page's public address, for search engines (the site's map is its "
                    "home page, https://fcc-wireless.dhk.io/); omit for local use")
    rn.add_argument("--site-links", action="store_true",
                    help="link the site's other pages (Search, States, For agents, Access) from the map's top bar")

    se = sub.add_parser("site-export", help="write the static JSON for the tower site (site/) from gold: one file "
                        "per structure page, state and city hubs, search shards")
    se.add_argument("--out", type=Path, required=True, help="the export folder (absolute path)")
    se.add_argument("--snapshot-date", type=date.fromisoformat, help="default: the latest ASR snapshot")
    se.add_argument("--uls-snapshot-date", type=date.fromisoformat,
                    help="the licence week; default: the latest ULS snapshot on or before the ASR snapshot")
    se.add_argument("--gate", choices=("linked", "current"), default="current",
                    help="which structures get a page: every built or granted one (current, default), or "
                    "only those with licensed transmitters or microwave paths (linked)")

    pb = sub.add_parser("publish", help="render the map from real data and push it to GitHub Pages "
                        "(the gh-pages branch); prints the push unless --execute")
    pb.add_argument("--snapshot-date", type=date.fromisoformat, help="default: the latest snapshot")
    pb.add_argument("--source", choices=("parquet", "bigquery"), default="parquet")
    pb.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    pb.add_argument("--dataset", default=bigquery.GOLD_DATASET)
    pb.add_argument("--domain", default="fcc-wireless.dhk.io",
                    help="custom domain for the Pages site, written to CNAME (default fcc-wireless.dhk.io); '' for none")
    pb.add_argument("--execute", action="store_true", help="push to gh-pages; without it, build and print only")

    vw = sub.add_parser("views", help="print (or with --execute run) the BigQuery map views for Data Studio")
    vw.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    vw.add_argument("--dataset", default=bigquery.GOLD_DATASET)
    vw.add_argument("--beams", action="store_true",
                    help="also the nominal beam wedge and microwave path views (needs the ULS gold tables)")
    vw.add_argument("--execute", action="store_true")

    dn = sub.add_parser("density", help="build the overlapping windows and every comparator on the corpus, "
                        "replay an update stream and score them (needs: uv sync --extra density)")
    dn.add_argument("--source", choices=("parquet", "bigquery", "pack"), default="parquet",
                    help="gold Parquet under --data (default), BigQuery, or a towers.json from render/publish")
    dn.add_argument("--pack", type=Path, help="towers.json path, with --source pack")
    dn.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    dn.add_argument("--dataset", default=bigquery.GOLD_DATASET)
    dn.add_argument("--snapshot-date", type=date.fromisoformat)
    dn.add_argument("--out", type=Path, help="results folder (default: results/<snapshot-date>)")
    dn.add_argument("--seed", type=int, default=1)
    dn.add_argument("--stream-ops", type=int, default=20000)
    dn.add_argument("--k", default=None, help="comma-separated K-means k values (default: the sweep in clusters.py)")
    dn.add_argument("--full-kmeans-max-k", type=int, default=3000,
                    help="largest k for full K-means; MiniBatch runs every k (default: %(default)s)")
    dn.add_argument("--squares", choices=("north-up", "plane"), default="north-up",
                    help="north-up cells along meridians and parallels (default), or the first run's squares "
                         "on the Albers plane, to reproduce the 2026-11-29 results")

    dq = sub.add_parser("density-bq", help="print (or with --execute run) the bq commands that load the grid "
                        "cells written by `density` and create the v_grid_cells view")
    dq.add_argument("--snapshot-date", type=date.fromisoformat, help="default: the latest density output")
    dq.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    dq.add_argument("--dataset", default=bigquery.GOLD_DATASET)
    dq.add_argument("--execute", action="store_true")

    # ULS licence files (issue #7): what radiates from each structure. Layers under <data>/uls/.
    ua = sub.add_parser("uls-acquire", help="download the complete FCC ULS licence zips into uls/raw/<date>/")
    ua.add_argument("--snapshot-date", type=date.fromisoformat)
    ua.add_argument("--families", default=",".join(uls_acquire.DEFAULT_FAMILIES),
                    help="comma-separated, from: %(default)s")
    ua.add_argument("--via", choices=("auto", "curl", "python"), default="auto")
    ur = sub.add_parser("uls-register", help="write a manifest for licence zips already placed in uls/raw/<date>/")
    ur.add_argument("snapshot_date", type=date.fromisoformat)
    ur.add_argument("--downloaded-at", metavar="DATE_OR_TIME", type=_downloaded_at,
                    help="when the zips were downloaded: a date (2026-12-04) or an ISO time with an offset; "
                    "recorded as retrieved_at (issue #74)")
    sub.add_parser("uls-sample", help="write the synthetic ULS sample snapshots into uls/raw/")
    for name, help_ in (("uls-build", "build ULS bronze, silver and gold for one snapshot (build ASR first)"),
                        ("uls-rebuild", "rebuild every ULS layer from all raw ULS snapshots, oldest first")):
        b = sub.add_parser(name, help=help_)
        if name == "uls-build":
            b.add_argument("snapshot_date", type=date.fromisoformat)
        b.add_argument("--suppressions", type=Path, default=HERE / "data" / "uls_suppressions.csv")
    ud = sub.add_parser("uls-ddl", help="regenerate bigquery/ddl/uls_*.sql, the ULS schema files and "
                        "docs/uls-data-dictionary.md")
    ud.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    ud.add_argument("--apply", action="store_true", help="print (or with --execute run) the bq commands")
    ud.add_argument("--execute", action="store_true")
    ude = sub.add_parser("uls-describe", help="print (or with --execute run) bq update commands for ULS descriptions")
    ude.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    ude.add_argument("--layers", default="bronze,silver,gold")
    ude.add_argument("--execute", action="store_true")
    ul = sub.add_parser("uls-bq-load", help="print (or with --execute run) bq load commands for a ULS snapshot")
    ul.add_argument("snapshot_date", type=date.fromisoformat)
    ul.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    ul.add_argument("--layers", default="bronze,silver,gold")
    ul.add_argument("--execute", action="store_true")
    ul.add_argument("--no-release-check", action="store_true",
                    help="reload an older snapshot that has no release manifest (the current release is checked by parity)")

    # Release manifest and parity (#66): one manifest per snapshot holds BigQuery and Hugging Face in lock step.
    rl = sub.add_parser("release", help="write <data>/release/<snapshot>/release-manifest.json from the local "
                        "silver and gold files (after build and uls-build)")
    rl.add_argument("snapshot_date", type=date.fromisoformat, help="the ASR snapshot; names the release")
    rl.add_argument("--uls-snapshot", type=date.fromisoformat, help="default: the same date")
    rl.add_argument("--transform-commit", help="commit the data was built from, when the build reports "
                    "predate #66 and did not record it")
    rl.add_argument("--force", action="store_true", help="replace an existing manifest that differs")

    rs = sub.add_parser("release-stage", help="check a staged Hugging Face folder against the release "
                        "manifest and copy the manifest into it; refuses on any difference")
    rs.add_argument("snapshot_date", type=date.fromisoformat)
    rs.add_argument("stage", type=Path, help="the folder hf-stage wrote")

    rm = sub.add_parser("release-mark", help="print (or with --execute run) the bq updates that put the "
                        "release manifest's SHA-256 in the gold and silver dataset descriptions")
    rm.add_argument("snapshot_date", type=date.fromisoformat)
    rm.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    rm.add_argument("--execute", action="store_true")

    py = sub.add_parser("parity", help="compare the local files, Hugging Face and (with --execute) BigQuery "
                        "with the release manifest; exits non-zero on any difference")
    py.add_argument("snapshot_date", type=date.fromisoformat)
    py.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    py.add_argument("--hf-repo", default="davehk/fcc-wireless-towers-and-links")
    py.add_argument("--hf-revision", default="main", help="branch or tag, e.g. snapshot-2026-11-29")
    py.add_argument("--no-bigquery", action="store_true")
    py.add_argument("--no-hf", action="store_true")
    py.add_argument("--expect-public", action="store_true",
                    help="also require gold and silver to be readable by allAuthenticatedUsers")
    py.add_argument("--execute", action="store_true",
                    help="run the BigQuery queries (read-only; they scan every silver and gold column)")

    hf = sub.add_parser("hf-stage", help="copy the gold Parquet files and write the Hugging Face dataset card "
                        "into an empty folder (uploads nothing)")
    hf.add_argument("--out", type=Path, required=True, help="empty folder to stage into")
    hf.add_argument("--repo", required=True, help="Hugging Face dataset repo id, for the card's examples")
    hf.add_argument("--tag", help="release tag the examples pin (default: snapshot-<ASR snapshot date>)")
    hf.add_argument("--manifest", type=Path, help="release manifest to ship beside the card (issue #66)")

    vr = sub.add_parser("vendor-run", help="run a vendor's views on the public layers (gold, and silver if the "
                        "vendor asks) and bundle its documents into an empty folder (publishes nothing)")
    vr.add_argument("name", help="folder name under vendors/")
    vr.add_argument("--out", type=Path, required=True, help="folder to write <out>/<name>/ into")
    vr.add_argument("--context", type=Path, help="a staged Hugging Face folder whose agent files to include")
    vc = sub.add_parser("vendor-check", help="validate vendors/*/vendor.yml and their view SQL (reads no data)")
    vc.add_argument("names", nargs="*", help="vendor folder names (default: all)")

    args = ap.parse_args(argv)
    if args.cmd == "acquire":
        print(acquire.acquire(args.data / "raw", snapshot_date=args.snapshot_date,
                              families=tuple(args.families.split(",")), via=args.via))
    elif args.cmd == "register":
        print(acquire.register_local(args.data / "raw" / args.snapshot_date.isoformat(), args.snapshot_date,
                                     args.downloaded_at))
    elif args.cmd in ("build", "rebuild"):
        opts = dict(suppressions=args.suppressions, backfill=not args.no_backfill)
        if args.cmd == "build":
            out = pipeline.build_snapshot(args.data, args.snapshot_date, **opts)
        else:
            out = pipeline.rebuild(args.data, **opts)
        print(json.dumps(out, indent=2, default=str))
    elif args.cmd == "delta":
        from . import delta
        out = delta.summary(args.data, args.change_date)
        print(json.dumps(out, indent=2))
        if out["missing"] or out["change_date"] is None:
            raise SystemExit(2)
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
        layers = tuple(args.layers.split(","))
        _release_gate(args, "asr", layers)
        bigquery.run(bigquery.load_commands(args.data, args.snapshot_date, args.project, layers),
                     execute=args.execute)
        _check_retention(args)
    elif args.cmd == "retention":
        raise SystemExit(bigquery.retention(args.project, execute=args.execute, check=args.check))
    elif args.cmd == "legacy":
        raise SystemExit(bigquery.legacy(args.project, execute=args.execute))
    elif args.cmd == "datasets":
        bigquery.run(bigquery.dataset_commands(args.project, create=args.create), execute=args.execute)
    elif args.cmd == "render":
        from .render import site
        out = args.out or args.data / "site"
        towers, beams = _render_data(args)
        grids, grid_cells = _grids_for(args, towers)
        for p in site.write_site(out, towers, beams, canonical=args.canonical, grids=grids,
                                 grid_cells=grid_cells, version=_version_args(args, towers),
                                 site_links=site.SITE_LINKS if args.site_links else None):
            print(p)
        print(f"{towers['meta']['count']} structures, {sum(t >= 0 for t in beams['ant']['tower'])} antennas, "
              f"{sum(t >= 0 for t in beams['path']['tower'])} microwave paths")
        _print_left_out(beams)
        _print_version(out)
        if args.serve:
            site.serve(out, args.serve)
    elif args.cmd == "publish":
        _publish(args)
    elif args.cmd == "site-export":
        from . import site_export
        if not args.out.is_absolute():
            sys.exit("site-export: --out must be an absolute path")
        try:
            meta = site_export.export(args.data / "gold", args.out, uls_gold=args.data / "uls" / "gold",
                                      snapshot_date=args.snapshot_date, gate=args.gate,
                                      uls_snapshot_date=args.uls_snapshot_date)
        except site_export.SiteExportError as e:
            sys.exit(f"site-export: {e}")
        print(json.dumps({k: meta[k] for k in ("snapshot_date", "uls_snapshot_date", "gate", "counts")},
                         indent=2, default=str))
    elif args.cmd == "views":
        from .render import views
        bigquery.run(views.view_commands(args.project, args.dataset, beams=args.beams), execute=args.execute)
    elif args.cmd == "density":
        _density(args)
    elif args.cmd == "density-bq":
        from .density import export
        root = args.data / "density"
        d = root / args.snapshot_date.isoformat() if args.snapshot_date else export.latest_dir(root)
        bigquery.run(export.bq_commands(d / "grid_cells.parquet", args.project, args.dataset), execute=args.execute)
    elif args.cmd.startswith("uls-"):
        _uls(args)
    elif args.cmd.startswith("release") or args.cmd == "parity":
        _release(args)
    elif args.cmd == "bq-public":
        bigquery.run(bigquery.public_access_commands(args.project, revoke=args.revoke), execute=args.execute)
    elif args.cmd == "hf-stage":
        _hf_stage(args)
    elif args.cmd == "vendor-run":
        from . import vendors
        r = vendors.run(args.name, args.data, args.out, context=args.context)
        for v in r["views"]:
            print(f"{v['rows']:>12,} {'row ' if v['rows'] == 1 else 'rows'}  {args.out / args.name / v['file']}")
        print(f"{len(r['documents'])} documents, record in {args.out / args.name / 'run.json'}")
    elif args.cmd == "vendor-check":
        from . import vendors
        for name in vendors.check(args.names or None):
            print(f"ok  vendors/{name}")



def _hf_stage(args) -> None:
    from . import huggingface
    s = huggingface.stage(args.data, args.out, args.repo, tag=args.tag, manifest=args.manifest)
    for t in s.tables:
        state = f"{t.bytes / 1e6:9.1f} MB" if t.staged else "  left out"
        print(f"{t.rows:>12,} rows {state}  {t.path}" + (f"  ({t.reason})" if not t.staged else ""))
    print(f"staged {len(s.included)} tables, {sum(t.rows for t in s.included):,} rows, card in {s.out / 'README.md'}")
    print(f"ASR snapshot {s.asr_snapshot}, ULS snapshot {s.uls_snapshot}")
    print(f"names withheld: {s.facts['asr_names_withheld']:,} ASR owner rows, "
          f"{s.facts['uls_names_withheld']:,} ULS licence rows; names left on them: 0")


def _uls(args) -> None:
    from .uls import bigquery as uls_bq, pipeline as uls_pipeline, sample as uls_sample
    raw = uls_pipeline.paths(args.data)["raw"]
    if args.cmd == "uls-acquire":
        print(uls_acquire.acquire(raw, snapshot_date=args.snapshot_date,
                                  families=tuple(args.families.split(",")), via=args.via))
    elif args.cmd == "uls-register":
        print(uls_acquire.register_local(raw / args.snapshot_date.isoformat(), args.snapshot_date,
                                         args.downloaded_at))
    elif args.cmd == "uls-sample":
        for p in uls_sample.write_sample(raw):
            print(p)
    elif args.cmd == "uls-build":
        print(json.dumps(uls_pipeline.build_snapshot(args.data, args.snapshot_date, args.suppressions),
                         indent=2, default=str))
    elif args.cmd == "uls-rebuild":
        print(json.dumps(uls_pipeline.rebuild(args.data, suppressions=args.suppressions), indent=2, default=str))
    elif args.cmd == "uls-ddl":
        if args.apply:
            uls_bq.apply_ddl(project=args.project, execute=args.execute)
        else:
            for p in uls_bq.write_ddl(project=args.project):
                print(p)
    elif args.cmd == "uls-describe":
        bigquery.run(uls_bq.describe_commands(args.project, tuple(args.layers.split(","))), execute=args.execute)
    elif args.cmd == "uls-bq-load":
        layers = tuple(args.layers.split(","))
        _release_gate(args, "uls", layers)
        bigquery.run(uls_bq.load_commands(args.data, args.snapshot_date, args.project, layers),
                     execute=args.execute)
        # The retention check runs at the end of publish-uls.sh, after uls-describe, so a
        # failed check never leaves a replaced table without its descriptions.


def _check_retention(args) -> None:
    """After a real ASR load (descriptions already restored), fail if anything would expire (#60)."""
    if args.execute and bigquery.retention(args.project, check=True):
        raise SystemExit("load done, but an expiration is set: run `fccasr retention` and clear it")


def _release_gate(args, family: str, layers: tuple) -> None:
    """A load of public layers runs only when the files match the release manifest (#66)."""
    from . import release
    if args.no_release_check:
        print("release check: skipped (--no-release-check)")
        return
    try:
        print(release.require_loadable(args.data, family, args.snapshot_date, layers, hashes=args.execute))
    except release.ReleaseError as exc:
        if args.execute:
            raise SystemExit(f"not loading: {exc}") from None
        print(f"release check: would refuse with --execute: {exc}")


def _release(args) -> None:
    from . import release
    snap = args.snapshot_date.isoformat()
    try:
        if args.cmd == "release":
            m = release.build_manifest(args.data, snap, args.uls_snapshot.isoformat() if args.uls_snapshot else None,
                                       transform_commit=args.transform_commit, code=release.build_code())
            p = release.write_manifest(args.data, m, force=args.force)
            manifest, sha = release.read_manifest(args.data, snap)
            print(p)
            print("\n".join(release.summary(manifest, sha)))
        elif args.cmd == "release-stage":
            dest, sha = release.stage(args.stage, args.data, snap)
            print(f"{args.stage} matches release {snap}; wrote {dest} (sha256 {sha})")
        elif args.cmd == "release-mark":
            _, sha = release.read_manifest(args.data, snap)
            bigquery.run(release.mark_commands(snap, sha, args.project), execute=args.execute)
        elif args.cmd == "parity":
            run_bq = args.execute and not args.no_bigquery
            if not args.no_bigquery and not args.execute:
                print("BigQuery: not checked; add --execute to run its read-only queries (one per dataset for "
                      "columns, options and fingerprints, plus bq show for access)")
            problems, report = release.parity(
                args.data, snap, project=args.project, expect_public=args.expect_public,
                bq_client=release.BQ(args.project) if run_bq else None,
                hub=None if args.no_hf else release.Hub(),
                hf_repo=args.hf_repo, hf_revision=args.hf_revision)
            print("\n".join(report))
            for p in problems:
                print("  " + p)
            if problems:
                raise SystemExit(f"parity failed: {len(problems)} problem(s)")
            print("parity OK")
    except (release.ReleaseError, RuntimeError) as exc:  # RuntimeError: a bq command failed
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()


def _density(args) -> None:
    from .density import clusters, corpus, run
    c = corpus.load(args.source, data_root=args.data, pack=args.pack, project_id=args.project,
                    dataset=args.dataset, snapshot_date=args.snapshot_date)
    out = args.out or HERE / "results" / (c.snapshot_date or "undated")
    ks = tuple(int(k) for k in args.k.split(",")) if args.k else clusters.K_SWEEP
    grids_dir = args.data / "density" / (c.snapshot_date or "undated")
    r = run.run(c, out, seed=args.seed, stream_ops=args.stream_ops, k_sweep=ks,
                full_kmeans_max_k=args.full_kmeans_max_k, data_dir=grids_dir,
                frame="plane" if args.squares == "plane" else "geo")
    print(f"{r['corpus']['points']:,} points, {r['total_seconds']:.0f} s; wrote {out}/grid-overlays.md and .json")
    e = r["exports"]
    print(f"grids: {grids_dir}/grid_cells.parquet ({e['grid_cells.parquet']['rows']:,} cells), "
          f"grids.json for the map ({e['grids.json']['bytes'] / 1048576:.1f} MB) and every cell of "
          f"{len(e['grids/']['layers'])} layers in grids/ ({e['grids/']['bytes'] / 1048576:.1f} MB); "
          "`fccasr render` picks it up, `fccasr density-bq` loads the cells to BigQuery")


def _grids_for(args, towers: dict) -> tuple[dict | None, dict]:
    """The density grid layer for this snapshot, and every cell of its north-up square layers: from a
    local `fccasr density` run if there is one, otherwise the copy committed under results/<snapshot>/."""
    from .density import export
    snap = towers["meta"].get("snapshot_date")
    if towers["meta"].get("synthetic") or not snap:
        return None, {}
    for p in (args.data / "density" / snap / "grids.json", HERE / "results" / snap / "grids.json"):
        if p.exists():
            grids = json.loads(p.read_text())
            cells = export.read_all_cells(p.parent / "grids")
            note = "" if grids.get("meta", {}).get("squares") else \
                " (squares on the Albers plane, drawn tilted; rerun `fccasr density` for north-up squares)"
            print(f"grid layer: {p}, all cells for {len(cells)} layers{note}")
            return grids, cells
    return None, {}


def _print_left_out(beams: dict) -> None:
    m = beams.get("meta", {})
    a, p = m.get("antennas_not_on_a_structure", 0), m.get("paths_not_on_a_structure", 0)
    if a or p:
        print(f"not on an ASR structure, drawn as {m.get('sites', 0)} licence sites: {a} antennas, {p} microwave paths")


def _uls_snapshot(args, towers: dict):
    """The licence week the map draws: --uls-snapshot-date, else the latest on or before its towers' week."""
    from .render import data as rdata
    if getattr(args, "uls_snapshot_date", None):
        return args.uls_snapshot_date
    if args.source != "parquet":
        return None
    snap = towers["meta"].get("snapshot_date")
    return rdata.uls_snapshot_from_parquet(args.data / "uls" / "gold",
                                           on_or_before=date.fromisoformat(snap) if snap else None)


def _version_args(args, towers: dict) -> dict:
    """What ``version.json`` needs beyond the payloads: the data root (for the download manifests),
    the ULS snapshot drawn, and the commit the map is rendered from."""
    from .render import version
    return {"data_root": args.data, "uls_snapshot": _uls_snapshot(args, towers),
            "code": version.code_info(HERE.parents[1], HERE)}


def _print_version(site_dir: Path) -> None:
    from .render import version
    p = Path(site_dir) / "version.json"
    if p.exists():
        print("\n".join(version.lines(json.loads(p.read_text()))))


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
    beams = rdata.empty_beams()
    uls_gold = args.data / "uls" / "gold"
    uls_snap = _uls_snapshot(args, towers)
    if args.source == "parquet" and uls_snap is not None:
        ants, paths_ = rdata.beams_from_parquet(uls_gold, uls_snap)
        beams = rdata.pack_beams(ants, paths_, towers, "ULS gold Parquet")
    elif args.source == "bigquery":
        try:
            ants, paths_ = rdata.beams_from_bigquery(args.project, args.dataset, uls_snap)
            beams = rdata.pack_beams(ants, paths_, towers, f"BigQuery {args.project}.{args.dataset}")
        except Exception as exc:  # noqa: BLE001 - the ULS tables may not be loaded yet
            print(f"no beams from BigQuery ({exc.__class__.__name__}); drawing towers only")
    return towers, beams


def _publish(args) -> None:
    from .render import publish, site
    towers, beams = _render_data(args)
    if towers["meta"].get("synthetic"):
        raise SystemExit("refusing to publish synthetic data")
    domain = args.domain or None
    canonical = f"https://{domain}/" if domain else "https://dhk.github.io/computational-experiments/"
    site_dir, pages_dir = args.data / "site", args.data / "pages"
    grids, grid_cells = _grids_for(args, towers)
    site.write_site(site_dir, towers, beams, canonical=canonical, grids=grids, grid_cells=grid_cells,
                    version=_version_args(args, towers))
    files = publish.build_pages(site_dir, pages_dir, domain)
    for name, size in files:
        print(f"{size / 1048576:10.1f} MB  {name}")
    print(f"{towers['meta']['count']} structures, {sum(t >= 0 for t in beams['ant']['tower'])} antennas, "
          f"{sum(t >= 0 for t in beams['path']['tower'])} microwave paths, snapshot {towers['meta']['snapshot_date']}")
    _print_left_out(beams)
    _print_version(site_dir)
    errors, warnings = publish.check_sizes(files)
    for w in warnings:
        print("warning:", w)
    if errors:
        raise SystemExit("not publishing: " + "; ".join(errors))
    repo = Path(__file__).resolve().parents[4]
    publish.push(pages_dir, repo, f"Publish the tower map, FCC snapshot {towers['meta']['snapshot_date']}",
                 execute=args.execute)

