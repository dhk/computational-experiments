"""Weekly download of the FCC complete ASR and ULS files: download and register only.

    uv run python -m fccasr.weekly --data <data root> [--dry-run]

The FCC rebuilds the complete files each Sunday and keeps no archive of past
weeks, so a week that is not downloaded is gone. This asks the FCC for each
file's ``Last-Modified`` date first and downloads only when that week is not
already in ``<data>/raw/<date>/`` (ASR) or ``<data>/uls/raw/<date>/`` (ULS).
The download is ``fccasr acquire`` and ``fccasr uls-acquire``, so each
``manifest.json`` records ``retrieved_at`` (issue #74). It never builds, loads,
publishes or deletes anything, and never writes into an existing snapshot folder.

Exit codes: 0 when every source was downloaded or already present, 1 on an
error, 2 when something needs a look (a folder without a manifest, no date from
the FCC, or files from different FCC builds in one download).
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import urllib.request
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from . import __version__
from . import acquire as asr_acquire
from .acquire import _last_modified_date, read_manifest
from .schema import COMPLETE_FILE_BASE_URL as ASR_BASE_URL
from .schema import FAMILIES as ASR_FAMILIES
from .uls import acquire as uls_acquire
from .uls.layouts import COMPLETE_FILE_BASE_URL as ULS_BASE_URL
from .uls.layouts import FAMILIES as ULS_FAMILIES

ASR_DEFAULT = ("reg", "app", "det")


@dataclass
class Result:
    source: str             # "asr" or "uls"
    status: str             # downloaded | present | would-download | incomplete | no-date | mixed-builds
    snapshot_date: str | None
    folder: str | None
    note: str = ""


def last_modified(url: str, via: str = "auto") -> str | None:
    """The ``Last-Modified`` header for ``url``, without downloading the file."""
    if via == "auto":
        via = "curl" if shutil.which("curl") else "python"
    if via == "curl":
        # HEAD first; some servers only answer a ranged GET with full headers.
        for extra in (["-I"], ["-r", "0-0", "-o", "/dev/null", "-D", "-"]):
            out = subprocess.run(["curl", "-fsSL", "--retry", "3", *extra, url],
                                 capture_output=True, text=True, check=False)
            if out.returncode == 0:
                found = [line.split(":", 1)[1].strip() for line in out.stdout.splitlines()
                         if line.lower().startswith("last-modified:")]
                if found:
                    return found[-1]  # the last response after redirects
        return None
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": f"fccasr/{__version__}"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.headers.get("Last-Modified")


def _check(source: str, raw_root: Path, probe_url: str, via: str) -> tuple[Result, date | None]:
    snap = _last_modified_date(last_modified(probe_url, via))
    if snap is None:
        return Result(source, "no-date", None, None,
                      f"no Last-Modified from {probe_url}; nothing downloaded"), None
    folder = raw_root / snap.isoformat()
    if (folder / "manifest.json").exists():
        return Result(source, "present", snap.isoformat(), str(folder)), None
    if folder.exists():
        return Result(source, "incomplete", snap.isoformat(), str(folder),
                      "folder exists without manifest.json; left alone, check it by hand"), None
    return Result(source, "would-download", snap.isoformat(), str(folder)), snap


def _mixed(folder: Path, snap: date) -> list[str]:
    """Files whose own Last-Modified date differs from the snapshot date."""
    files = read_manifest(folder)["files"]
    return sorted(f"{info['file']} ({_last_modified_date(info.get('last_modified'))})"
                  for info in files.values()
                  if _last_modified_date(info.get("last_modified")) not in (None, snap))


def run(data_root: Path, *, dry_run: bool = False, via: str = "auto",
        asr_families=ASR_DEFAULT, uls_families=tuple(ULS_FAMILIES),
        asr_base_url: str = ASR_BASE_URL, uls_base_url: str = ULS_BASE_URL) -> list[Result]:
    data_root = Path(data_root)
    sources = []
    if asr_families:
        sources.append(("asr", data_root / "raw", asr_base_url + ASR_FAMILIES[asr_families[0]]["zip"],
                        lambda root, snap: asr_acquire.acquire(root, base_url=asr_base_url, snapshot_date=snap,
                                                               families=tuple(asr_families), via=via)))
    if uls_families:
        sources.append(("uls", uls_acquire.uls_raw_root(data_root), uls_base_url + ULS_FAMILIES[uls_families[0]],
                        lambda root, snap: uls_acquire.acquire(root, base_url=uls_base_url, snapshot_date=snap,
                                                               families=tuple(uls_families), via=via)))
    results = []
    for source, raw_root, probe, fetch in sources:
        result, snap = _check(source, raw_root, probe, via)
        if snap is not None and not dry_run:
            folder = fetch(raw_root, snap)
            mixed = _mixed(folder, snap)
            result = Result(source, "mixed-builds" if mixed else "downloaded", snap.isoformat(), str(folder),
                            ("files from another FCC build: " + ", ".join(mixed)) if mixed else "")
        results.append(result)
    return results


def check_week(data_root: Path, week: date) -> list[str]:
    """Why ``week`` is not fit to build and release automatically: a source with no manifest, or one
    whose files come from another FCC build (what ``run`` reports as mixed-builds). Empty when fit."""
    problems = []
    for source, folder in (("asr", Path(data_root) / "raw" / week.isoformat()),
                           ("uls", uls_acquire.uls_raw_root(Path(data_root)) / week.isoformat())):
        if not (folder / "manifest.json").exists():
            problems.append(f"{source}: no manifest.json in {folder}")
            continue
        mixed = _mixed(folder, week)
        if mixed:
            problems.append(f"{source}: files from another FCC build: " + ", ".join(mixed))
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m fccasr.weekly", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, required=True, help="data root, for example $D")
    ap.add_argument("--dry-run", action="store_true", help="check the FCC dates and report; download nothing")
    ap.add_argument("--via", choices=("auto", "curl", "python"), default="auto")
    ap.add_argument("--asr-families", default=",".join(ASR_DEFAULT), help="'' to skip ASR")
    ap.add_argument("--uls-families", default=",".join(ULS_FAMILIES), help="'' to skip ULS")
    ap.add_argument("--check-week", type=date.fromisoformat, metavar="DATE",
                    help="download nothing; exit 2 unless DATE has both manifests and no mixed FCC builds "
                    "(scripts/weekly-release.sh runs this before an automatic build and release)")
    args = ap.parse_args(argv)
    if not args.data.is_dir():
        ap.error(f"--data {args.data} is not a folder")
    if args.check_week:
        problems = check_week(args.data, args.check_week)
        print(json.dumps({"week": args.check_week.isoformat(), "fit": not problems, "problems": problems}, indent=2))
        return 2 if problems else 0
    started = datetime.now(UTC).isoformat(timespec="seconds")
    results = run(args.data, dry_run=args.dry_run, via=args.via,
                  asr_families=tuple(f for f in args.asr_families.split(",") if f),
                  uls_families=tuple(f for f in args.uls_families.split(",") if f))
    print(json.dumps({"started": started, "dry_run": args.dry_run,
                      "results": [asdict(r) for r in results]}, indent=2))
    ok = {"downloaded", "present", "would-download"}
    return 0 if all(r.status in ok for r in results) else 2


if __name__ == "__main__":
    sys.exit(main())
