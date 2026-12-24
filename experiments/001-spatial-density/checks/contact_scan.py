"""Count contact-shaped strings in the public silver and gold Parquet files (#64).

    uv run python checks/contact_scan.py --data <data root> [--snapshot 2026-11-29]

Read-only. It opens each public silver and gold file under --data (ASR in
silver/ and gold/, ULS in uls/silver/ and uls/gold/), and for every text column
counts the non-null values that look like an email address, a phone number, a
street address or a PO box. It prints table names, column names and counts only.
It never prints a value, so nothing a person filed reaches the terminal.

Bronze is not scanned: it is private and holds the contact fields by design.

Two kinds of line need reading differently:
* `structure_street_address` and `location_address` say where a tower or licensed
  site stands. The FCC publishes them as the site's location, not as a contact
  address, so a street hit there is marked "site location (expected)".
* A column the pipeline should have emptied (person-name parts, signature names,
  contact fields) is listed with its non-null count even when no pattern matches,
  marked "SHOULD BE EMPTY", because any value there is a problem.

`--strict` turns the launch runbook's step 4 STOP rule into the exit code, for the
weekly Cloud Run job: 1 if any column stops the release, else 0. `--allow` names
columns (label<TAB>column, one a line) that DHK checked privately in DuckDB and
found not to be contact data; they never stop it.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

from fccasr import contact

# RE2 patterns (DuckDB's regexp engine). Each is meant to over-count: a hit is a
# row to review privately, not proof of a contact detail.
# The email, phone and PO box patterns are the ones the pipeline uses to withhold a
# published name (fccasr/contact.py), so after a rebuild they count 0 in name columns.
PATTERNS = {
    "email": contact.EMAIL,
    "phone": contact.PHONE,
    "street": r"(?i)\b\d{1,6}\s+([NSEW]\.?\s+)?[A-Za-z0-9'.-]+(\s+[A-Za-z0-9'.-]+){0,3}\s+"
              r"(st|street|ave|avenue|rd|road|blvd|boulevard|dr|drive|ln|lane|ct|court|way|pl|place|"
              r"hwy|highway|pkwy|parkway|ter|terrace|cir|circle|sq|square|trl|trail)\b",
    "po_box": contact.PO_BOX,
}
SITE_ADDRESS_COLUMNS = {"structure_street_address", "location_address"}
# Owner and licensee name columns: street-shaped business names here are left as they are
# (DHK, 2026-12-07, #64), so a street hit in them does not stop the release under --strict.
NAME_COLUMNS = {"entity_name", "licensee_name"}
SHOULD_BE_EMPTY = {"first_name", "mi", "middle_initial", "last_name", "suffix",
                   "signature_first_name", "signature_middle_initial", "signature_last_name",
                   "signature_suffix", "signature_last_or", "signature_first_or", "signature_mi_or",
                   "signature_suffix_or", "phone", "fax", "email", "internet_address", "street_address",
                   "po_box"}  # attention lines are published with their name (PR 84)


def public_files(data: Path, snapshot: str | None) -> list[tuple[str, Path]]:
    """(label, path) for every public silver and gold Parquet file under ``data``."""
    found = []
    for prefix, root in (("asr", data), ("uls", data / "uls")):
        for layer in ("silver", "gold"):
            base = root / layer
            if not base.is_dir():
                continue
            for f in sorted(base.glob("*.parquet")):  # cumulative silver, and all of gold
                found.append((f"{prefix}.{layer}.{f.stem}", f))
            if layer != "silver":
                continue
            for t in sorted(p for p in base.iterdir() if p.is_dir()):  # <table>/<date>/data.parquet
                snaps = sorted(s for s in t.iterdir() if (s / "data.parquet").exists())
                snaps = [s for s in snaps if s.name == snapshot] if snapshot else snaps[-1:]
                found += [(f"{prefix}.silver.{t.name}@{s.name}", s / "data.parquet") for s in snaps]
    return found


def quote(col: str) -> str:
    return '"' + col.replace('"', '""') + '"'


def literal(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", type=Path, required=True, help="data root holding silver/, gold/ and uls/")
    ap.add_argument("--snapshot", help="per-snapshot silver date to scan (default: the latest of each table)")
    ap.add_argument("--strict", action="store_true",
                    help="exit 1 on anything the launch runbook's step 4 calls a STOP, for unattended runs")
    ap.add_argument("--allow", type=Path,
                    help="file of label<TAB>column lines checked privately and found not to be contact data")
    a = ap.parse_args()
    allowed = set()
    if a.allow and a.allow.exists():
        allowed = {tuple(line.split("\t")[:2]) for line in a.allow.read_text().splitlines()
                   if line.strip() and not line.startswith("#")}
    files = public_files(a.data, a.snapshot)
    if not files:
        sys.exit(f"no silver or gold Parquet under {a.data}")

    con = duckdb.connect()
    names = list(PATTERNS)
    print("\t".join(["table", "column", "non_null", *names, "note"]))
    to_review = 0
    stops = 0
    for label, path in files:
        text_cols = [f.name for f in pq.read_schema(path) if str(f.type) in ("string", "large_string")]
        if not text_cols:
            continue
        exprs = []
        for c in text_cols:
            exprs.append(f"count({quote(c)})")
            exprs += [f"count(*) filter (where regexp_matches({quote(c)}, {literal(p)}))"
                      for p in PATTERNS.values()]
        row = con.sql(f"select {', '.join(exprs)} from read_parquet({literal(str(path))})").fetchone()
        width = 1 + len(names)
        for i, c in enumerate(text_cols):
            non_null, *hits = row[i * width:(i + 1) * width]
            if c in SHOULD_BE_EMPTY and non_null:
                note = "SHOULD BE EMPTY"
            elif c in SITE_ADDRESS_COLUMNS and any(hits):
                note = "site location (expected)"
            elif any(hits):
                note = "review"
            else:
                continue
            to_review += note != "site location (expected)"
            stops += a.strict and _is_stop(label, c, note, dict(zip(names, hits)), allowed)
            print("\t".join([label, c, str(non_null), *map(str, hits), note]))
    print(f"# scanned {len(files)} files; {to_review} column(s) to review; no values printed", file=sys.stderr)
    if a.strict:
        print(f"# {'STOP' if stops else 'ok'}: {stops} column(s) stop an unattended release", file=sys.stderr)
        return 1 if stops else 0
    return 0


def _is_stop(label: str, column: str, note: str, hits: dict, allowed: set) -> bool:
    """The runbook's step 4 rule: any SHOULD BE EMPTY column, and any review column with an email,
    phone or PO box hit, or with a street hit outside the name columns. Columns on the allow list,
    which DHK checked privately and found not to be contact data, are skipped."""
    if (label.split("@")[0], column) in allowed or (label, column) in allowed:
        return False
    if note == "SHOULD BE EMPTY":
        return True
    if note != "review":
        return False
    return bool(hits["email"] or hits["phone"] or hits["po_box"]
                or (hits["street"] and column not in NAME_COLUMNS))


if __name__ == "__main__":
    sys.exit(main())
