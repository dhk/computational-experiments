"""Compare a new release manifest's row counts with the last release's, before anything is published.

    uv run python checks/rowcount_guard.py <new manifest> <previous manifest> [--max-change 0.05]

Read-only. It stands in for DHK's look at the row counts when the weekly Cloud Run job publishes
without anyone watching. For every public table in the previous manifest it compares the row count
with the new one, matched on family, layer and table name (per-snapshot silver tables match the
same table on the new date). It prints counts only and exits 1 if:

* a table in the previous release is missing from the new manifest;
* a gold or cumulative silver table had rows and has none, or moves by more than --max-change
  (a share: 0.05 is 5%).

Per-snapshot silver tables are printed but never stop the release on their counts: the release
manifest already allows a record type to be absent from one week's FCC files. New tables print as
"new" and pass. With no previous manifest
(the first release) it prints the counts and passes.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _key(t: dict) -> tuple[str, str, str]:
    return (t.get("family", ""), t["layer"], t["name"])


def compare(new: dict, old: dict | None, max_change: float) -> tuple[list[str], list[str]]:
    """Lines to print, and the problems that stop the release."""
    new_t = {_key(t): t for t in new["tables"]}
    if old is None:
        return [f"{'.'.join(k)}\t{t['rows']}\tfirst release" for k, t in sorted(new_t.items())], []
    old_t = {_key(t): t for t in old["tables"]}
    lines, problems = [], []
    for k in sorted(set(old_t) | set(new_t)):
        label = ".".join(k)
        o, n = old_t.get(k), new_t.get(k)
        if n is None:
            lines.append(f"{label}\t{o['rows']}\t-\tmissing")
            problems.append(f"{label} is in the previous release and missing from this one")
            continue
        if o is None:
            lines.append(f"{label}\t-\t{n['rows']}\tnew")
            continue
        before, after = int(o["rows"]), int(n["rows"])
        change = (after - before) / before if before else (0.0 if after == 0 else float("inf"))
        lines.append(f"{label}\t{before}\t{after}\t{change:+.2%}")
        if n.get("scope") == "snapshot":
            continue  # a record type can be absent from one week's FCC files; printed, never a stop
        if before and not after:
            problems.append(f"{label} had {before:,} rows and has none")
        elif abs(change) > max_change:
            problems.append(f"{label} moved {change:+.2%} ({before:,} to {after:,}), over {max_change:.0%}")
    return lines, problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("new", type=Path)
    ap.add_argument("previous", type=Path, nargs="?", help="omit for the first release")
    ap.add_argument("--max-change", type=float, default=0.05)
    a = ap.parse_args(argv)
    new = json.loads(a.new.read_text())
    old = json.loads(a.previous.read_text()) if a.previous else None
    lines, problems = compare(new, old, a.max_change)
    print("table\tprevious\tnew\tchange")
    print("\n".join(lines))
    for p in problems:
        print(f"STOP: {p}", file=sys.stderr)
    print(f"# {'STOP' if problems else 'ok'}: {len(problems)} problem(s)", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
