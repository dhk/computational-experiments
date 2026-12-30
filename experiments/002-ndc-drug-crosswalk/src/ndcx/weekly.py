"""Weekly refresh: fetch only the sources that changed, build the snapshot, check it, and optionally load it.

    uv run python -m ndcx.weekly --data <data root> [--dry-run] [--no-build] [--publish]

Each source publishes on its own schedule (``docs/weekly-refresh.md``), so this asks
each one whether it changed since the last snapshot before downloading anything:

- FDA NDC Directory, excluded products, NSDE and RxNorm prescribable: the HTTP
  ``Last-Modified`` date;
- NADAC, SDUD and the MDRP product file: the dataset's ``modified`` date in
  data.medicaid.gov's catalogue.

A source whose date matches the last snapshot that has it is skipped. One with a new
date, or no date, is downloaded and kept only if its SHA-256 differs. Changed files go
into ``raw/<today>/`` with a manifest; if nothing changed there is no new snapshot.
ASP has no stable address and stays a hand step: the result says which quarter the
latest ASP files are for, as a reminder that doesn't change the exit code. A missing source is normal: its layer is not refreshed and
no history is closed.

NLM's MeSH files are named by production year (``desc2026.zip``), and a year's address stops
working when NLM moves on. So the refresh tries next year's file first, then this year's, down to
the newest year already held, and the first that is unchanged or downloads as a real zip settles
that file. If none does, the build keeps the last good files from ``raw/``, and the run carries a
``warnings`` line instead of failing. It needs a look only when there is no earlier file to keep,
or when the newest one held is from an earlier year than the snapshot after ``MESH_STALE_AFTER``
(1 March): NLM released 2026 MeSH XML on 15 January 2026.

Then, unless ``--no-build``, it builds the snapshot and compares the build with the
previous one (new column surprises, a gold table that shrank by more than 10% or to
zero, a new reject reason in bulk). Without ``--publish`` it stops there: the snapshot
waits for gate C in ``docs/runbook.md``. With ``--publish``, and only if those checks
are clean and ``bq-sync`` has nothing to do, it runs ``bq-load --execute`` and then
``bq-check``.

It never writes into an existing snapshot folder, never starts while an earlier
snapshot is downloaded but not built, and skips the run if the last snapshot is
younger than ``--min-days`` (so a retry later in the week does nothing).

Exit codes: 0 when done (nothing new, built and waiting, or published); 1 on an error;
2 when something needs a look (see ``attention`` in the printed result).
"""

from __future__ import annotations

import argparse
import email.utils
import json
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from . import __version__, acquire, dataroot, pipeline
from .acquire import MANIFEST, read_manifest, sha256_file, write_manifest
from .sources import MESH_FAMILIES, MESH_URL, SOURCES, find_files

# FDA's page for NSDE gives this fixed address and says "The report is updated every day".
NSDE_URL = "https://download.open.fda.gov/Comprehensive_NDC_SPL_Data_Elements_File.zip"
GOLD_DROP = 0.10          # a gold table that loses more than this share of rows needs a look
REJECT_LIMIT = 500        # a reject reason other than cpt_withheld above this needs a look
STAGING = ".weekly-staging"
# (month, day): from this date a snapshot whose newest MeSH file is from an earlier year needs a look.
MESH_STALE_AFTER = (3, 1)


@dataclass
class Target:
    name: str                       # file name in raw/<date>/
    url: str
    modified: str | None = None     # data.medicaid.gov catalogue date, when the source has one
    unzip_csv: bool = False         # keep the one CSV inside the zip instead of the zip (NSDE)
    family: str | None = None       # set on alternatives for one file (MeSH years), newest first


@dataclass
class Decision:
    name: str
    url: str
    status: str                     # new | changed | unchanged | no-date, then kept | same | failed
    signal: str | None = None       # the date that was compared
    previous: str | None = None     # snapshot holding the last copy of this URL
    note: str = ""


def held_mesh(raw_root: Path, family: str, before: date) -> tuple[int, str, str] | None:
    """(year, snapshot, file name) of the newest-year MeSH file of ``family`` in a snapshot of ``raw/``
    dated before ``before`` that has a manifest: the files a build of ``before`` can carry forward."""
    pattern = MESH_FAMILIES[family][1]
    best = None
    for day in pipeline.raw_snapshots(Path(raw_root).parent):
        snap = Path(raw_root) / day.isoformat()
        if day >= before:  # raw_snapshots lists only folders with a manifest
            continue
        for f in find_files(snap, pattern):
            m = re.search(r"(\d{4})\.zip$", f.name)
            if m and (best is None or int(m.group(1)) >= best[0]):
                best = (int(m.group(1)), snap.name, f.name)
    return best


def mesh_targets(raw_root: Path | None, today: date) -> list[Target]:
    """For each MeSH file, next year's address first, then each earlier year down to the newest held
    (this year when none is held). Never an older year than one already held."""
    out = []
    for family, (prefix, _) in MESH_FAMILIES.items():
        held = held_mesh(raw_root, family, today) if raw_root is not None else None
        floor = held[0] if held else today.year
        for year in range(max(today.year + 1, floor), floor - 1, -1):
            out.append(Target(f"{prefix}{year}.zip", f"{MESH_URL}{prefix}{year}.zip", family=family))
    return out


def default_targets(via: str = "auto", catalogue: list[dict] | None = None, raw_root: Path | None = None,
                    today: date | None = None) -> tuple[list[Target], list[str]]:
    """Every source with a stable address, and anything that stopped one being found."""
    attention = []
    families = {s.family for s in SOURCES if s.acquire_url} - set(MESH_FAMILIES)
    targets = [Target(name, url) for name, url in acquire.acquire_targets(families).items()]
    targets += mesh_targets(raw_root, today or datetime.now(UTC).date())
    targets.append(Target("nsde.zip", NSDE_URL, unzip_csv=True))
    try:
        catalogue = catalogue if catalogue is not None else acquire.fetch_medicaid_catalogue()
    except Exception as exc:  # noqa: BLE001 - report and carry on with the other sources
        attention.append(f"data.medicaid.gov catalogue unreachable ({exc}); NADAC, SDUD and MDRP skipped")
        return targets, attention
    found = acquire.medicaid_targets(catalogue)
    for prefix in acquire.MEDICAID_DATASETS:
        if not any(n.startswith(prefix) for n in found):
            attention.append(f"{prefix}: no dataset matched in data.medicaid.gov's catalogue")
    modified = {}
    for item in catalogue:
        for d in item.get("distribution") or []:
            if d.get("downloadURL"):
                modified[d["downloadURL"]] = item.get("modified")
    targets += [Target(name, url, modified=modified.get(url)) for name, url in found.items()]
    return targets, attention


def last_modified(url: str, via: str = "auto") -> str | None:
    """The ``Last-Modified`` header for ``url``, without downloading the file."""
    if via == "auto":
        via = "curl" if shutil.which("curl") else "python"
    if via == "curl":
        # HEAD first; some servers only send full headers for a ranged GET.
        for extra in (["-I"], ["-r", "0-0", "-o", "/dev/null", "-D", "-"]):
            out = subprocess.run(["curl", "-fsSL", "--retry", "3", "--max-time", "120", *extra, url],
                                 capture_output=True, text=True, check=False)
            if out.returncode == 0:
                found = [line.split(":", 1)[1].strip() for line in out.stdout.splitlines()
                         if line.lower().startswith("last-modified:")]
                if found:
                    return found[-1]  # the last response after redirects
        return None
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": f"ndcx/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.headers.get("Last-Modified")
    except OSError:
        return None


def _when(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        return email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        pass
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def previous_copies(raw_root: Path, before: date) -> dict[str, tuple[str, dict]]:
    """URL -> (snapshot, manifest entry) for the latest earlier snapshot that downloaded it."""
    out: dict[str, tuple[str, dict]] = {}
    for snap in pipeline.raw_snapshots(raw_root.parent):
        if snap >= before:
            continue
        for info in read_manifest(raw_root / snap.isoformat())["files"].values():
            if info.get("url"):
                out[info["url"]] = (snap.isoformat(), info)
    return out


def plan(targets: list[Target], previous: dict[str, tuple[str, dict]], via: str = "auto") -> list[Decision]:
    decisions = []
    for t in targets:
        snap, prev = previous.get(t.url, (None, None))
        if t.modified is not None:
            signal, before = t.modified, (prev or {}).get("catalogue_modified")
        else:
            signal, before = last_modified(t.url, via), (prev or {}).get("last_modified")
        if prev is None:
            status = "new"
        elif _when(signal) is None:
            status = "no-date"
        elif _when(before) is not None and _when(signal) == _when(before):
            status = "unchanged"
        else:
            status = "changed"
        decisions.append(Decision(t.name, t.url, status, signal, snap))
    return decisions


def _download(t: Target, staging: Path, snap: date, via: str) -> tuple[str, dict]:
    """Fetch one target into ``staging``; returns the kept file's name and its manifest entry."""
    info = acquire._fetch(t.url, staging / t.name, via=via)
    if t.modified is not None:
        info["catalogue_modified"] = t.modified
    if not t.unzip_csv:
        return t.name, info
    with zipfile.ZipFile(staging / t.name) as z:
        csvs = [m for m in z.namelist() if m.lower().endswith(".csv")]
        if len(csvs) != 1:
            raise ValueError(f"{t.url} holds {len(csvs)} CSV files, expected one: {csvs}")
        name = f"nsde_{snap:%Y%m%d}.csv"
        with z.open(csvs[0]) as src, open(staging / name, "wb") as out:
            shutil.copyfileobj(src, out)
    (staging / t.name).unlink()
    info.update(member=csvs[0], zip_sha256=info["sha256"], sha256=sha256_file(staging / name),
                bytes=(staging / name).stat().st_size)
    return name, info


def compare(previous: dict | None, current: dict) -> list[str]:
    """Reasons a build should not go to BigQuery unattended. Both are ``pipeline.summary`` dicts."""
    problems = []
    before = (previous or {}).get("bronze", {})
    for table, s in current["bronze"].items():
        if not isinstance(s, dict):
            continue
        for k in ("missing_columns", "unexpected_columns", "header_not_found", "member_not_found"):
            seen = before.get(table, {}).get(k) if isinstance(before.get(table), dict) else None
            if s.get(k) and s[k] != seen:
                problems.append(f"{table}: {k} {s[k]}")
    old_rejects = (previous or {}).get("rejects_by_reason", {})
    for reason, n in current.get("rejects_by_reason", {}).items():
        if reason != "cpt_withheld" and n > REJECT_LIMIT and reason not in old_rejects:
            problems.append(f"rejects: {n:,} {reason}, a reason the previous snapshot didn't have")
    old_gold, gold = (previous or {}).get("gold_rows") or {}, current.get("gold_rows") or {}
    for table, n in old_gold.items():
        m = gold.get(table)
        if isinstance(n, int) and n > 0 and (not m or m < n * (1 - GOLD_DROP)):
            problems.append(f"gold {table}: {n:,} rows before, {m or 0:,} now")
    allowed = current.get("coverage_drop_allowed")
    if allowed:  # a person allowed it for one build; an unattended run still stops for a look
        problems.append(f"ICD-10-CM mapping coverage drop allowed ({allowed['reason']}): "
                        + "; ".join(allowed["problems"]))
    return problems


def mesh_check(raw_root: Path, snap: date, targets: list[Target], settled: set[str],
               failed: dict[str, list[str]], kept: dict[str, dict]) -> tuple[list[str], list[str]]:
    """(warnings, attention) for the MeSH files after the downloads: a file with no year that is
    unchanged or downloaded keeps the last good one, and the newest year held must be current."""
    warnings, attention = [], []
    for family in dict.fromkeys(t.family for t in targets if t.family):
        held = held_mesh(raw_root, family, snap)
        new = [int(m.group(1)) for n in kept if (m := re.search(r"(\d{4})\.zip$", n))
               and n.startswith(MESH_FAMILIES[family][0])]
        year = max([*new, *([held[0]] if held else [])], default=None)
        if family not in settled:
            tried = "; ".join(failed.get(family, [])) or "nothing tried"
            if held is None:
                attention.append(f"{family}: no MeSH file downloaded and none held to fall back on ({tried})")
                continue
            warnings.append(f"{family}: no MeSH file downloaded ({tried}); the build keeps {held[2]} "
                            f"from raw/{held[1]}")
        if year is not None and year < snap.year and (snap.month, snap.day) >= MESH_STALE_AFTER:
            attention.append(f"{family}: the newest MeSH file held is for {year}, and NLM usually releases "
                             f"{snap.year} by January; check NLM's MeSH download page")
    return warnings, attention


def asp_reminder(raw_root: Path, today: date) -> str | None:
    """CMS posts each quarter's ASP files a few weeks before it starts; say if the next one is missing."""
    quarters = {m.group(1) + "q" + m.group(2)
                for p in raw_root.glob("*/asp_payment_limit*.csv")
                for m in [re.search(r"(20\d\d)q([1-4])", p.name.lower())] if m}
    ahead = today + timedelta(days=30)
    due = f"{ahead.year}q{(ahead.month - 1) // 3 + 1}"
    latest = max(quarters) if quarters else None
    if latest is None or latest < due:
        return (f"ASP: latest files held are for {latest or 'no quarter'}; {due} may be posted by now. "
                "Place them by hand (runbook phase 2).")
    return None


def _ndcx(data_root: Path, *args: str, capture: bool = False) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-m", "ndcx", "--data", str(data_root), *args]
    print("$ ndcx " + " ".join(args), flush=True)
    return subprocess.run(cmd, capture_output=capture, text=True, check=False)


def publish(data_root: Path, snap: date, ndcx=_ndcx) -> list[str]:
    """bq-sync dry run, then bq-load --execute and bq-check. Returns problems; stops at the first."""
    sync = ndcx(data_root, "bq-sync", capture=True)
    print(sync.stdout, end="")
    if sync.returncode or "nothing to do" not in sync.stdout:
        return ["bq-sync shows differences: gate B in docs/runbook.md, nothing loaded"]
    if ndcx(data_root, "bq-load", snap.isoformat(), "--execute").returncode:
        return ["bq-load --execute failed partway: public tables may mix snapshots, report at once"]
    if ndcx(data_root, "bq-check", snap.isoformat()).returncode:
        return ["bq-check found problems after the load (see the log)"]
    return []


def run(data_root: Path, snapshot_date: date | None = None, *, dry_run: bool = False, build: bool = True,
        publish_after: bool = False, workers: int | None = 1, min_days: int = 6, via: str = "auto",
        targets: list[Target] | None = None, ndcx=_ndcx) -> dict:
    data_root = Path(data_root)
    raw = data_root / "raw"
    snap = snapshot_date or datetime.now(UTC).date()
    snap_dir = raw / snap.isoformat()
    result: dict = {"snapshot_date": snap.isoformat(), "status": None, "sources": [], "attention": [],
                    "warnings": []}
    att = result["attention"]

    def done(status: str) -> dict:
        result["status"] = status
        return result

    snaps = pipeline.raw_snapshots(data_root)
    reports = data_root / "reports"
    unbuilt = [s.isoformat() for s in snaps if s < snap and not (reports / f"{s.isoformat()}.json").exists()]
    if snap_dir.exists():
        if not (snap_dir / MANIFEST).exists():
            att.append(f"{snap_dir} exists without {MANIFEST}; left alone, check it by hand")
            return done("needs-a-look")
        if (reports / f"{snap.isoformat()}.json").exists():
            return done("already-built")
        att.append(f"{snap_dir} is downloaded but not built: build it by hand (runbook phase 3)")
        return done("needs-a-look")
    if unbuilt:
        att.append(f"snapshot(s) {unbuilt} downloaded but not built; build them first (runbook phase 3)")
        return done("needs-a-look")
    earlier = [s for s in snaps if s < snap]
    if earlier and (snap - earlier[-1]).days < min_days:
        result["note"] = f"last snapshot {earlier[-1]} is under {min_days} days old"
        return done("too-soon")

    if targets is None:
        targets, notes = default_targets(via, raw_root=raw, today=snap)
        att += notes
    decisions = plan(targets, previous_copies(raw, snap), via)
    result["sources"] = decisions
    if reminder := asp_reminder(raw, snap):
        result["reminders"] = [reminder]
    fetch = [d for d in decisions if d.status != "unchanged"]
    if dry_run or not fetch:
        return done("dry-run" if dry_run else "nothing-new")

    staging = data_root / STAGING / snap.isoformat()
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    by_url = {t.url: t for t in targets}
    previous = previous_copies(raw, snap)
    kept: dict[str, dict] = {}
    settled: set[str] = set()                 # MeSH files with a year that is unchanged or downloaded
    failed: dict[str, list[str]] = {}
    for d in decisions:                       # in target order: each MeSH file's newest year first
        t = by_url[d.url]
        if t.family in settled:
            if d.status != "unchanged":
                d.status, d.note = "skipped", "a newer year of this file is held or downloaded"
            continue
        if d.status == "unchanged":
            if t.family:
                settled.add(t.family)
            continue
        try:
            name, info = _download(t, staging, snap, via)
        except Exception as exc:  # noqa: BLE001 - one source failing must not stop the others
            d.status, d.note = "failed", str(exc)
            if t.family:  # another year may settle it; mesh_check reports it if none does
                failed.setdefault(t.family, []).append(f"{d.name}: {exc}")
            else:
                att.append(f"{d.name}: download failed ({exc})")
            continue
        if t.family:
            settled.add(t.family)
        prev = previous.get(d.url, (None, {}))[1]
        same = prev and (prev.get("zip_sha256") or prev.get("sha256")) == (info.get("zip_sha256") or info["sha256"])
        if same:
            d.status, d.note = "same", "new date, same bytes as last time"
            (staging / name).unlink()
        else:
            d.status = "kept"
            kept[name] = info
    for d in decisions:  # next year's file not out yet is normal once another year settled it
        if d.status == "failed" and by_url[d.url].family in settled:
            d.status = "unavailable"
    warned, stale = mesh_check(raw, snap, targets, settled, failed, kept)
    result["warnings"] += warned
    att += stale
    if not kept:
        shutil.rmtree(staging)
        return done("nothing-new")
    snap_dir.mkdir(parents=True)
    for name in kept:
        (staging / name).replace(snap_dir / name)
    shutil.rmtree(staging)
    write_manifest(snap_dir, snap, kept)
    result["kept"] = sorted(kept)
    if not build:
        return done("downloaded")

    try:
        report = pipeline.build_snapshot(data_root, snap, workers=workers)
    except pipeline.MissingSourceError as exc:  # a file did not load, or a source is missing: no gold, no record
        att.append(str(exc))
        return done("needs-a-look")
    summary = pipeline.summary(report)
    result["build"] = {k: summary[k] for k in ("gold_rows", "rejects_by_reason") if k in summary}
    prev_report = reports / f"{earlier[-1].isoformat()}.json" if earlier else None
    before = pipeline.summary(json.loads(prev_report.read_text())) if prev_report and prev_report.exists() else None
    att += compare(before, summary)
    if att:  # a source that failed or a build surprise: nothing goes to BigQuery unattended
        return done("needs-a-look")
    if not publish_after:
        return done("built-waiting-for-load")
    problems = publish(data_root, snap, ndcx)
    if problems:
        att += problems
        return done("needs-a-look")
    return done("published")


OK = {"nothing-new", "already-built", "too-soon", "dry-run", "downloaded", "built-waiting-for-load", "published"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ndcx.weekly", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, required=True, help="data root (absolute)")
    ap.add_argument("--snapshot-date", type=date.fromisoformat, help="default: today, UTC")
    ap.add_argument("--dry-run", action="store_true", help="ask each source for its date and report; download nothing")
    ap.add_argument("--no-build", action="store_true", help="download and register only")
    ap.add_argument("--publish", action="store_true",
                    help="after a clean build, bq-load --execute and bq-check (changes public data)")
    ap.add_argument("--workers", type=int, default=1, help="bronze sources parsed at once (default 1: unattended)")
    ap.add_argument("--min-days", type=int, default=6, help="skip if the last snapshot is younger than this")
    ap.add_argument("--via", choices=("auto", "curl", "python"), default="auto")
    args = ap.parse_args(argv)
    if not args.data.is_dir():
        ap.error(f"--data {args.data} is not a folder")
    dataroot.require(args.data, "weekly-refresh", ("shared",))  # downloads land in the shared folder only
    started = datetime.now(UTC).isoformat(timespec="seconds")
    try:
        with dataroot.lock(args.data, "weekly-refresh"):  # no rebuild or hand download at the same time
            result = run(args.data, args.snapshot_date, dry_run=args.dry_run, build=not args.no_build,
                         publish_after=args.publish, workers=args.workers, min_days=args.min_days, via=args.via)
        code = 0 if result["status"] in OK and not result["attention"] else 2
    except Exception as exc:  # noqa: BLE001 - the cron log needs the reason
        result, code = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}, 1
    result = {"started": started, "finished": datetime.now(UTC).isoformat(timespec="seconds"),
              "exit": code, **result}
    text = json.dumps(result, indent=2, default=lambda o: asdict(o) if isinstance(o, Decision) else str(o))
    print(text)
    logs = args.data / "logs"
    logs.mkdir(exist_ok=True)
    (logs / "weekly-refresh.last.json").write_text(text + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
