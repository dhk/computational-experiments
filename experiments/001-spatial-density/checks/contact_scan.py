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
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

# RE2 patterns (DuckDB's regexp engine). Each is meant to over-count: a hit is a
# row to review privately, not proof of a contact detail.
PATTERNS = {
    "email": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}",
    # A North American number with separators, or a phone word followed by digits.
    # Bare 10-digit runs are left out on purpose: FRNs and file numbers are 10 digits.
    "phone": r"(\(\s*[2-9]\d{2}\s*\)\s*|\b[2-9]\d{2}[\s.-])[2-9]\d{2}[\s.-]\d{4}\b"
             r"|(?i:\b(tel|phone|ph|fax|cell|mobile)\b)[\s:.#]*\+?\d",
    "street": r"(?i)\b\d{1,6}\s+([NSEW]\.?\s+)?[A-Za-z0-9'.-]+(\s+[A-Za-z0-9'.-]+){0,3}\s+"
              r"(st|street|ave|avenue|rd|road|blvd|boulevard|dr|drive|ln|lane|ct|court|way|pl|place|"
              r"hwy|highway|pkwy|parkway|ter|terrace|cir|circle|sq|square|trl|trail)\b",
    "po_box": r"(?i)\bp\.?\s*o\.?\s*box\b|\bpost\s+office\s+box\b",
}
SITE_ADDRESS_COLUMNS = {"structure_street_address", "location_address"}
SHOULD_BE_EMPTY = {"first_name", "mi", "middle_initial", "last_name", "suffix",
                   "signature_first_name", "signature_middle_initial", "signature_last_name",
                   "signature_suffix", "signature_last_or", "signature_first_or", "signature_mi_or",
                   "signature_suffix_or", "phone", "fax", "email", "internet_address", "street_address",
                   "po_box", "attention_line"}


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
    a = ap.parse_args()
    files = public_files(a.data, a.snapshot)
    if not files:
        sys.exit(f"no silver or gold Parquet under {a.data}")

    con = duckdb.connect()
    names = list(PATTERNS)
    print("\t".join(["table", "column", "non_null", *names, "note"]))
    to_review = 0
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
            print("\t".join([label, c, str(non_null), *map(str, hits), note]))
    print(f"# scanned {len(files)} files; {to_review} column(s) to review; no values printed", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
