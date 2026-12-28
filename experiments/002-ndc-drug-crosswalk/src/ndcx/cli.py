"""Command line: ``uv run ndcx <command>`` (or ``python -m ndcx <command>``)."""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import sys
from datetime import date
from pathlib import Path

from . import acquire, bigquery, dataroot, pipeline, sample, site
from .bronze import LOG_FORMAT

HERE = Path(__file__).resolve().parents[2]  # experiments/002-ndc-drug-crosswalk

# The kind of data folder (dataroot.ROLES) each command may use; commands not listed take no data folder.
ROLES_FOR = {
    "acquire": ("shared",), "register": ("shared",),
    "build": ("shared", "trial"), "rebuild": ("shared", "trial"), "sample": ("trial",),
    "bq-load": ("shared",), "bq-public": ("shared",), "bq-check": ("shared",),
    "site-export": ("shared",), "hf-stage": ("shared",), "changes": ("shared", "trial"),
    "release-notes": ("shared", "trial"),
}
# Commands that only read the data folder; every other one above holds its lock (dataroot.lock).
READ_ONLY = {"bq-check", "changes", "release-notes"}  # release-notes writes CHANGELOG.md, not data


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="ndcx", description=__doc__)
    ap.add_argument("--data", type=Path, help=f"data root, absolute (default: ${dataroot.ENV}; there is no other "
                    "default, so a worktree's own data/ is never used by accident)")
    ap.add_argument("-q", "--quiet", action="store_true", help="no progress lines on stderr")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("acquire", help="download the FDA NDC zips, RxNorm prescribable release and (with --medicaid) CMS files into raw/<date>/")
    a.add_argument("--snapshot-date", type=date.fromisoformat)
    a.add_argument("--via", choices=("auto", "curl", "python"), default="auto")
    a.add_argument("--medicaid", action="store_true",
                   help="also fetch NADAC, SDUD and the MDRP product file via data.medicaid.gov's catalogue")
    a.add_argument("--nadac-year", type=int, help="NADAC year to fetch (default: latest)")
    a.add_argument("--sdud-year", type=int, help="SDUD year to fetch (default: latest; it is large)")
    a.add_argument("--list", action="store_true", help="print what would be downloaded, and download nothing")
    a.add_argument("--source", action="append", metavar="FAMILY",
                   help="download only this file family (repeatable), e.g. medrt, mesh_desc, mesh_supp")

    r = sub.add_parser("register", help="add files placed by hand in raw/<date>/ to its manifest")
    r.add_argument("snapshot_date", type=date.fromisoformat)

    b = sub.add_parser("build", help="build bronze, silver and gold for one snapshot")
    b.add_argument("snapshot_date", type=date.fromisoformat)
    b.add_argument("--workers", type=int, help="sources parsed at once in bronze (default: CPU count; 1 = one at a time)")
    b.add_argument("--full-report", action="store_true",
                   help="print the whole JSON report (it is always written to reports/<date>.json)")
    b.add_argument("--allow-coverage-drop", metavar="REASON",
                   help="build gold even if the ICD-10-CM mapping lost coverage; the report keeps REASON")
    rb = sub.add_parser("rebuild", help="rebuild every layer from all raw snapshots, oldest first")
    rb.add_argument("--allow-coverage-drop", metavar="REASON",
                    help="build gold even if the ICD-10-CM mapping lost coverage; the report keeps REASON")
    sub.add_parser("sample", help="write the made-up sample snapshots into raw/ (trial folders only)")

    dr = sub.add_parser("data-root", help="mark --data as the shared data folder or a trial one "
                        "(prints until --execute); see dataroot.py")
    dr.add_argument("role", choices=dataroot.ROLES)
    dr.add_argument("--execute", action="store_true")

    d = sub.add_parser("ddl", help="regenerate bigquery/ddl/*.sql")
    d.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    d.add_argument("--out", type=Path, default=HERE / "bigquery" / "ddl")
    d.add_argument("--apply", action="store_true", help="print (or with --execute run) the bq commands")
    d.add_argument("--execute", action="store_true")

    l = sub.add_parser("bq-load", help="print (or with --execute run) bq load commands for a snapshot")
    l.add_argument("snapshot_date", type=date.fromisoformat)
    l.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    l.add_argument("--layers", default="bronze,silver,gold")
    l.add_argument("--allow-empty", action="append", default=[], metavar="DATASET.TABLE",
                   help="let this table's empty local file replace rows in BigQuery (repeatable)")
    l.add_argument("--all-snapshots", action="store_true",
                   help="also reload every earlier snapshot's bronze and silver partitions, as the last "
                   "`ndcx rebuild` made and recorded them, so BigQuery matches the whole local build")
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
                         "readable by any Google account; bronze is never included. A grant with --execute "
                         "runs bq-check for --snapshot first and refuses if it finds a problem")
    pa_.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    pa_.add_argument("--snapshot", type=date.fromisoformat, help="the loaded snapshot bq-check compares against")
    pa_.add_argument("--revoke", action="store_true")
    pa_.add_argument("--execute", action="store_true")

    ck = sub.add_parser("bq-check", help="read-only: is BigQuery ready to go public? Row counts against the local "
                        "build, no CPT codes in silver or gold, bronze private, nothing expires, definitions match")
    ck.add_argument("snapshot_date", type=date.fromisoformat)
    ck.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    ck.add_argument("--all-snapshots", action="store_true",
                    help="also compare every earlier snapshot's partitions (after bq-load --all-snapshots)")

    rt = sub.add_parser("retention", help="list every table, partition or dataset expiration; --execute clears "
                        "them; --check only fails if any is set")
    rt.add_argument("--project", default=bigquery.DEFAULT_PROJECT)
    rt_mode = rt.add_mutually_exclusive_group()
    rt_mode.add_argument("--execute", action="store_true")
    rt_mode.add_argument("--check", action="store_true")

    se = sub.add_parser("site-export", help="write the static JSON for the public drug site (brief 003) from gold")
    se.add_argument("--snapshot", type=date.fromisoformat, help="refuse unless gold holds this snapshot")
    se.add_argument("--out", type=Path, help="output folder (default: <data>/site/<snapshot>)")
    se.add_argument("--previous", type=Path, help="earlier export to compare the change report and each page's "
                    "data with, so unchanged pages keep their last_changed date "
                    "(default: --out if it is an export, else the newest earlier <data>/site/<date>)")
    se.add_argument("--revision-reason", help="why a rebuilt week changed, recorded on each revised week")

    ch = sub.add_parser("changes", help="print each week's change counts from gold (writes nothing)")
    ch.add_argument("--week", type=date.fromisoformat, help="print this week's full report instead of the counts")

    rn = sub.add_parser("release-notes", help="print a snapshot's generated changelog block (data counts, row "
                        "counts, table definition changes); --write puts it into CHANGELOG.md")
    rn.add_argument("snapshot_date", type=date.fromisoformat)
    rn.add_argument("--since", metavar="REF", help="git ref whose table definitions to compare with (default: the "
                    "commit recorded on the previous entry; none means first release)")
    rn.add_argument("--write", action="store_true", help="write the block into CHANGELOG.md, adding the entry if "
                    "needed (the Unreleased notes become its words) and recording this commit on it")
    cc = sub.add_parser("changelog-check", help="fail if CHANGELOG.md is malformed, if definition files changed "
                        "since --base without it, or if --snapshot has no finished entry (takes no data folder)")
    cc.add_argument("--base", metavar="REF", help="compare files changed since this ref (a pull request's base)")
    cc.add_argument("--snapshot", type=date.fromisoformat, help="the snapshot about to be released")

    hf = sub.add_parser("hf-stage", help="copy one snapshot's gold Parquet files and write the Hugging Face card, "
                        "agent files and release manifest into an empty folder (uploads nothing)")
    hf.add_argument("snapshot_date", type=date.fromisoformat, help="the snapshot loaded into BigQuery; the gold "
                    "files' latest snapshot must be this one")
    hf.add_argument("--out", type=Path, required=True, help="empty folder to stage into")
    hf.add_argument("--repo", default="davehk/ndc-drug-crosswalk", help="Hugging Face dataset repo id (default: %(default)s)")
    hf.add_argument("--tag", help="release tag the card and agent files pin (default: snapshot-<date>)")

    hc = sub.add_parser("hf-check", help="read-only: compare a Hugging Face revision with a staged folder's "
                        "release manifest; exits non-zero on any difference")
    hc.add_argument("stage", type=Path, help="the folder hf-stage wrote")
    hc.add_argument("--revision", default="main", help="branch or tag (default: %(default)s)")

    dp = sub.add_parser("dashboards-prep", help="write the small Parquet files the six dashboard demos read, from "
                        "published gold (a Hugging Face revision by default, or a local gold folder)")
    dp.add_argument("--source", help="folder or https base URL holding <gold table>.parquet "
                    "(default: the pinned Hugging Face release)")
    dp.add_argument("--out", type=Path, required=True, help="folder for the dashboard Parquet files")

    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING if args.quiet else logging.INFO, format=LOG_FORMAT,
                        stream=sys.stderr)
    listing = args.cmd == "acquire" and args.list  # prints addresses, touches no folder
    if (args.cmd in ROLES_FOR and not listing) or args.cmd == "data-root":
        args.data = dataroot.resolve(args.data)
        if args.cmd in ROLES_FOR:
            dataroot.require(args.data, args.cmd, ROLES_FOR[args.cmd])
    with contextlib.ExitStack() as held:
        if (args.cmd in ROLES_FOR and args.cmd not in READ_ONLY and not listing) \
                or (args.cmd == "data-root" and args.execute and args.data.is_dir()):
            held.enter_context(dataroot.lock(args.data, args.cmd))
        _run(args)


def _run(args) -> None:
    if args.cmd == "data-root":
        dataroot.mark(args.data, args.role, execute=args.execute)
    elif args.cmd == "acquire":
        try:
            targets = acquire.acquire_targets(set(args.source) if args.source else None)
        except ValueError as e:
            sys.exit(f"acquire: {e}")
        if args.medicaid:
            targets |= acquire.medicaid_targets(acquire.fetch_medicaid_catalogue(),
                                                {"nadac": args.nadac_year, "sdud": args.sdud_year})
        if args.list:
            print(json.dumps(targets, indent=2))
        else:
            try:
                print(acquire.acquire(args.data / "raw", snapshot_date=args.snapshot_date, targets=targets,
                                      via=args.via))
            except FileExistsError as e:
                sys.exit(f"acquire: {e}")
    elif args.cmd == "register":
        m = acquire.register_local(args.data / "raw" / args.snapshot_date.isoformat(), args.snapshot_date)
        print(json.dumps(m, indent=2))
    elif args.cmd == "build":
        try:
            report = pipeline.build_snapshot(args.data, args.snapshot_date, workers=args.workers,
                                             allow_coverage_drop=args.allow_coverage_drop)
        except pipeline.MissingSourceError as e:
            sys.exit(str(e))
        print(json.dumps(report if args.full_report else pipeline.summary(report), indent=2, default=str))
    elif args.cmd == "rebuild":
        try:
            reports = pipeline.rebuild(args.data, allow_coverage_drop=args.allow_coverage_drop)
        except pipeline.MissingSourceError as e:
            sys.exit(str(e))
        print(json.dumps(reports, indent=2, default=str))
        if reports:
            last = pipeline.summary(reports[-1])
            print(f"rebuild {last['snapshot_date']}: sources " + ", ".join(
                f"{f} {st}" for f, st in last.get("sources", {}).items()), file=sys.stderr)
            print(f"rebuild {last['snapshot_date']}: gold tables changed since the last build: "
                  f"{len(last.get('gold_changes', {}))}", file=sys.stderr)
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
        layers = tuple(args.layers.split(","))
        problems = bigquery.load_problems(args.data, args.snapshot_date, args.project, layers,
                                          allow_empty=tuple(args.allow_empty), live=args.execute)
        if args.all_snapshots:
            problems += bigquery.older_load_problems(args.data, args.snapshot_date, layers)
        for p in problems:
            print(f"PROBLEM  {p}")
        if problems:
            sys.exit(f"bq-load: nothing loaded; {len(problems)} problem(s) above")
        if not args.execute:
            print("# with --execute, bq-load first refuses any whole table whose rows an empty local file would replace")
        cmds = [c for d in (bigquery.older_snapshots(args.data) if args.all_snapshots else [])
                for c in bigquery.load_commands(args.data, d, args.project, layers, partitions_only=True)]
        bigquery.run(cmds + bigquery.load_commands(args.data, args.snapshot_date, args.project, layers),
                     execute=args.execute)
        if args.execute:
            # A load with --replace can reset a table's schema, so put the definitions back.
            bigquery.sync(HERE / "bigquery" / "schemas", HERE / "bigquery" / "ddl", args.project, execute=True,
                          layers=layers)
            if bigquery.retention(args.project, check=True):
                sys.exit("bq-load: loaded, but something in these datasets expires; run `ndcx retention`")
        else:
            print("# with --execute, bq-sync then reapplies column descriptions to the loaded tables")
    elif args.cmd == "bq-sync":
        bigquery.sync(HERE / "bigquery" / "schemas", HERE / "bigquery" / "ddl", args.project,
                      execute=args.execute, layers=tuple(args.layers.split(",")))
    elif args.cmd == "datasets":
        bigquery.run(bigquery.dataset_commands(args.project, create=args.create), execute=args.execute)
    elif args.cmd == "bq-public":
        if args.execute and not args.revoke:
            if args.snapshot is None:
                sys.exit("bq-public --execute needs --snapshot <date>: the grant runs bq-check against it first")
            if bigquery.public_check(args.data, args.snapshot, args.project):
                sys.exit("bq-public: not granting; fix the problems above and run it again")
        bigquery.run(bigquery.public_access_commands(args.project, revoke=args.revoke), execute=args.execute)
    elif args.cmd == "bq-check":
        sys.exit(1 if bigquery.public_check(args.data, args.snapshot_date, args.project,
                                            all_snapshots=args.all_snapshots) else 0)
    elif args.cmd == "hf-stage":
        _hf_stage(args)
    elif args.cmd == "dashboards-prep":
        from . import dashboards
        print(json.dumps(dashboards.prep(args.source or dashboards.HF_BASE, args.out), indent=2))
    elif args.cmd == "hf-check":
        from . import huggingface
        problems = huggingface.hub_problems(args.stage, revision=args.revision)
        for p in problems:
            print(f"PROBLEM  {p}")
        print("hf-check OK" if not problems else f"hf-check: {len(problems)} problem(s)")
        sys.exit(1 if problems else 0)
    elif args.cmd == "retention":
        sys.exit(bigquery.retention(args.project, execute=args.execute, check=args.check))
    elif args.cmd == "site-export":
        out = args.out
        if out is None:
            snap = args.snapshot or site.snapshot_of(site._con(args.data / "gold"))
            out = args.data / "site" / snap.isoformat()
        try:
            result = site.export_site(args.data, out, snapshot=args.snapshot, previous=args.previous,
                                      revision_reason=args.revision_reason)
        except site.SiteExportError as e:
            sys.exit(f"site-export: {e}")
        print(json.dumps({"out": str(out), **result}, indent=2))
    elif args.cmd == "changes":
        from . import changes
        try:
            result = changes.summary(args.data / "gold", week_ending=args.week)
        except changes.ChangesError as e:
            sys.exit(f"changes: {e}")
        print(json.dumps(result, indent=2, default=site._jsonable))
    elif args.cmd == "release-notes":
        _release_notes(args)
    elif args.cmd == "changelog-check":
        _changelog_check(args)


def _release_notes(args) -> None:
    from . import changelog, changes
    text = changelog.CHANGELOG.read_text()
    since = args.since or changelog.previous_code(text, args.snapshot_date)
    try:
        block = changelog.block_for(args.data, args.snapshot_date, since)
    except (changelog.ChangelogError, changes.ChangesError) as e:
        sys.exit(f"release-notes: {e}")
    if not args.write:
        print(block)
        return
    code = changelog._git("rev-parse", "--short", "HEAD").strip()
    if changelog._git("status", "--porcelain", "--", str(HERE / "src"), str(HERE / "bigquery")).strip():
        code += "+dirty"
    changelog.CHANGELOG.write_text(changelog.write_entry(text, args.snapshot_date, block, code))
    print(f"release-notes: wrote the {args.snapshot_date} entry in {changelog.CHANGELOG}; say what changed above "
          "its block, then commit it", file=sys.stderr)


def _changelog_check(args) -> None:
    from . import changelog
    found = changelog.problems(changelog.CHANGELOG.read_text(), args.snapshot)
    if args.base:
        hit = changelog.missing_entry(changelog.changed_files(args.base))
        if hit:
            found.append("these change what a published table holds or how it is described, but CHANGELOG.md "
                         "is unchanged; add a line under Unreleased (or label the pull request 'no changelog' "
                         "if users will not notice): " + ", ".join(hit))
    for p in found:
        print(f"PROBLEM  {p}")
    print("changelog-check OK" if not found else f"changelog-check: {len(found)} problem(s)")
    sys.exit(1 if found else 0)


def _hf_stage(args) -> None:
    from . import huggingface
    s = huggingface.stage(args.data, args.out, args.snapshot_date.isoformat(), repo=args.repo, tag=args.tag)
    for t in s.tables:
        state = f"{t.bytes / 1e6:9.1f} MB" if t.staged else "  left out"
        print(f"{t.rows:>12,} rows {state}  {t.path}" + (f"  ({t.reason})" if not t.staged else ""))
    print(f"staged {len(s.included)} tables, {sum(t.rows for t in s.included):,} rows, snapshot {s.snapshot}, "
          f"tag {s.tag}, commit {s.commit or 'unknown'}")
    print(f"card {s.out / 'README.md'}; agent files and {huggingface.MANIFEST} beside it")

if __name__ == "__main__":
    main()
