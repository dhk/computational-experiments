"""Counts only: is every withheld name and attention line still blank after a rebuild?

    uv run python checks/names_withheld.py --data <data root>

Read-only. It opens the public layers under --data (ASR gold/dim_owner and silver
reg_en/app_en; ULS uls/gold/uls_dim_licence and uls/silver/uls_en, newest snapshot)
and prints counts only. Every printed value goes through ``emit``, which takes
numbers only, so no name, FRN or attention text can reach the terminal.

The rule (DHK, 2026-12-05, 2026-12-06 and 2026-12-07; code in ``fccasr.withhold``):
a name is withheld where the type is Individual or not given, unless the same filer
files as a business, or (ASR only) holds 10 or more current structures. A name or an
attention line that holds an email, a phone number or a PO box is withheld whoever
filed it (#64, ``fccasr.contact``). The attention line is published only where the
name is. The pipeline records the outcome in
``name_withheld`` (``licensee_name_withheld`` in uls_dim_licence).

Lines that must be 0 end in ``(must be 0)``; the exit code is 1 if any is not.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import duckdb

from fccasr.contact import holds_contact

TYPE_WITHHELD = "(nullif(upper(trim({c})), '') is null or upper(trim({c})) = 'I')"
FAILURES: list[str] = []


def emit(label: str, value, must_be_zero: bool = False) -> None:
    """Print one count. Refuses anything that isn't a number, so no text value can print."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"emit takes numbers only, got {type(value).__name__} for {label!r}")
    if must_be_zero:
        label += " (must be 0)"
        if value:
            FAILURES.append(label)
    print(f"  {label}: {value}")


def newest(table_dir: Path) -> Path | None:
    snaps = sorted(p for p in table_dir.glob("????-??-??") if (p / "data.parquet").exists()) \
        if table_dir.is_dir() else []
    return snaps[-1] / "data.parquet" if snaps else None


def dim_counts(con, path: Path, name: str, flag: str, type_col: str) -> None:
    t = TYPE_WITHHELD.format(c=type_col)
    rows, cur, withheld, left, missing, by_contact, contact_left, by_rule, by_rule_nameless = con.sql(f"""
        select count(*), count(*) filter (where is_current),
               count(*) filter (where is_current and {flag}),
               count(*) filter (where {flag} and {name} is not null),
               count(*) filter (where {flag} is null and {name} is not null),
               count(*) filter (where is_current and {flag} and not {t}),
               count(*) filter (where coalesce({holds_contact(name)}, false)),
               count(*) filter (where is_current and {t} and not {flag}),
               count(*) filter (where is_current and {t} and not {flag} and {name} is null)
        from read_parquet('{path}')
    """).fetchone()
    emit("rows (all versions)", rows)
    emit("current rows", cur)
    emit("current rows with name withheld", withheld)
    emit("current rows, Individual or missing type, name published by the business or holdings rule", by_rule)
    emit("  of those, no entity name filed (nothing to show)", by_rule_nameless)
    emit("current rows with a business type withheld for contact text in the name", by_contact)
    emit("names left on withheld rows, any version", left, True)
    emit("rows with a name but no withheld flag", missing, True)
    emit("published names holding an email, phone number or PO box", contact_left, True)


def en_counts(con, path: Path, attention: str, type_col: str) -> None:
    t = TYPE_WITHHELD.format(c=type_col)
    rows, withheld, att_pub, names_left, att_left, missing, by_contact, contact_left = con.sql(f"""
        select count(*), count(*) filter (where name_withheld),
               count(*) filter (where not name_withheld and {attention} is not null),
               count(*) filter (where name_withheld and entity_name is not null),
               count(*) filter (where name_withheld and {attention} is not null),
               count(*) filter (where name_withheld is null),
               count(*) filter (where name_withheld and not {t}),
               count(*) filter (where coalesce({holds_contact('entity_name')}, false)
                                   or coalesce({holds_contact(attention)}, false))
        from read_parquet('{path}')
    """).fetchone()
    emit("rows", rows)
    emit("rows with name withheld", withheld)
    emit("rows with attention published (name published)", att_pub)
    emit("names left on withheld rows", names_left, True)
    emit("attention lines left on withheld rows", att_left, True)
    emit("rows with a business type withheld for contact text in the name", by_contact)
    emit("rows with no withheld flag", missing, True)
    emit("published names or attention lines holding an email, phone number or PO box", contact_left, True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Counts only: withheld names and attention lines after a rebuild.")
    ap.add_argument("--data", type=Path, required=True, help="data root (holds gold/, silver/ and uls/)")
    data = ap.parse_args(argv).data.resolve()
    FAILURES.clear()
    con = duckdb.connect()  # in memory; reads parquet, writes nothing
    seen = 0
    checks = (
        ("ASR gold dim_owner", data / "gold" / "dim_owner.parquet", "dim"),
        ("ASR silver reg_en (newest snapshot)", newest(data / "silver" / "reg_en"), "asr_en"),
        ("ASR silver app_en (newest snapshot)", newest(data / "silver" / "app_en"), "asr_en"),
        ("ULS gold uls_dim_licence", data / "uls" / "gold" / "uls_dim_licence.parquet", "uls_dim"),
        ("ULS silver uls_en (newest snapshot)", newest(data / "uls" / "silver" / "uls_en"), "uls_en"),
    )
    for label, path, kind in checks:
        if path is None or not path.exists():
            print(f"\n{label}: not found under the data folder, skipped")
            continue
        seen += 1
        print(f"\n{label}")
        if kind == "dim":
            dim_counts(con, path, "entity_name", "name_withheld", "entity_type_code")
        elif kind == "uls_dim":
            dim_counts(con, path, "licensee_name", "licensee_name_withheld", "licensee_applicant_type_code")
        elif kind == "asr_en":
            en_counts(con, path, "attention", "entity_type_code")
        else:
            en_counts(con, path, "attention_line", "applicant_type_code")
    print(f"\nresult: {'FAIL' if FAILURES else 'ok'} ({len(FAILURES)} must-be-0 lines not 0)")
    if not seen:
        return 2
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
