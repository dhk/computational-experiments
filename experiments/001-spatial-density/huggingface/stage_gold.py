"""Stage the gold tables for a Hugging Face dataset upload, with its dataset card.

    uv run python huggingface/stage_gold.py --data <data root> --out <empty folder> --repo <org/name>

Copies <data>/gold/*.parquet to <out>/data/asr/ and <data>/uls/gold/*.parquet to
<out>/data/uls/, then writes <out>/README.md from card.md with the snapshot dates and
row counts read from the files. It uploads nothing.

It refuses to stage, and says why, if gold could expose a person:
* a column that holds contact details or personal name parts;
* an owner name where the owner's entity type is Individual or not given;
* a licensee name where the licensee's applicant type is Individual.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
ASR_TABLES = ("dim_structure", "dim_owner", "dim_status", "dim_date",
              "fact_registration_snapshot", "fact_registration_change")
ULS_TABLES = ("uls_dim_licence", "uls_fact_antenna_snapshot", "uls_fact_microwave_path",
              "uls_bridge_structure_location")
PRIVATE_COLUMNS = {"phone", "fax", "email", "internet_address", "street_address", "po_box", "attention_line",
                   "first_name", "mi", "last_name", "suffix"}


def privacy_problems(files: dict[str, Path]) -> list[str]:
    con = duckdb.connect()
    problems = []
    for name, path in files.items():
        cols = set(pq.read_schema(path).names)
        if bad := sorted(cols & PRIVATE_COLUMNS):
            problems.append(f"{name} has private columns {bad}")
    [(n,)] = con.sql(f"""select count(*) from read_parquet('{files["dim_owner"]}')
                         where entity_name is not null
                           and (nullif(upper(trim(entity_type_code)), '') is null
                                or upper(trim(entity_type_code)) = 'I')""").fetchall()
    if n:
        problems.append(f"dim_owner shows {n} names of owners whose entity type is Individual or not given")
    [(n,)] = con.sql(f"""select count(*) from read_parquet('{files["uls_dim_licence"]}')
                         where licensee_name is not null
                           and upper(trim(licensee_applicant_type_code)) = 'I'""").fetchall()
    if n:
        problems.append(f"uls_dim_licence shows {n} names of individual licensees")
    return problems


def uls_names_without_type(path: Path) -> int:
    """Licensee names kept where the applicant type is missing (the ASR rule withholds those)."""
    [(n,)] = duckdb.sql(f"""select count(*) from read_parquet('{path}') where licensee_name is not null
                            and nullif(trim(licensee_applicant_type_code), '') is null""").fetchall()
    return n


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", type=Path, required=True, help="data root that holds gold/ and uls/gold/")
    ap.add_argument("--out", type=Path, required=True, help="empty folder to stage into")
    ap.add_argument("--repo", required=True, help="Hugging Face dataset repo id, for the card's example")
    a = ap.parse_args()
    if a.out.exists() and any(a.out.iterdir()):
        sys.exit(f"{a.out} is not empty")
    files = {t: a.data / "gold" / f"{t}.parquet" for t in ASR_TABLES}
    files |= {t: a.data / "uls" / "gold" / f"{t}.parquet" for t in ULS_TABLES}
    if missing := [str(p) for p in files.values() if not p.exists()]:
        sys.exit("missing gold files, run the rebuilds first:\n  " + "\n  ".join(missing))
    if problems := privacy_problems(files):
        sys.exit("not staged, gold could expose people:\n  " + "\n  ".join(problems))

    asr_snap = duckdb.sql(f"select max(snapshot_date) from read_parquet('{files['fact_registration_snapshot']}')").fetchone()[0]
    uls_snap = duckdb.sql(f"select max(snapshot_date) from read_parquet('{files['uls_fact_antenna_snapshot']}')").fetchone()[0]
    rows = []
    for name, src in files.items():
        group = "asr" if name in ASR_TABLES else "uls"
        dest = a.out / "data" / group / f"{name}.parquet"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        rows.append((group, name, pq.read_metadata(dest).num_rows, dest.stat().st_size))

    configs = "\n".join(f"- config_name: {name}\n  data_files: data/{group}/{name}.parquet"
                        for group, name, _, _ in rows)
    table = "\n".join(f"| `{name}` | {'ASR' if group == 'asr' else 'ULS'} | {n:,} | {size / 1e6:,.1f} MB |"
                      for group, name, n, size in rows)
    total = sum(n for _, _, n, _ in rows)
    card = (HERE / "card.md").read_text(encoding="utf-8")
    for key, value in {"{{configs}}": configs, "{{tables}}": table, "{{asr_snapshot}}": str(asr_snap),
                       "{{uls_snapshot}}": str(uls_snap), "{{repo}}": a.repo, "{{size_category}}": size_category(total)}.items():
        card = card.replace(key, value)
    (a.out / "README.md").write_text(card, encoding="utf-8")

    print(f"staged {len(rows)} tables, {total:,} rows, in {a.out}")
    print(f"ASR snapshot {asr_snap}, ULS snapshot {uls_snap}")
    print(f"licensee names kept with no applicant type: {uls_names_without_type(files['uls_dim_licence']):,}")
    return 0


def size_category(n: int) -> str:
    for limit, label in ((1e3, "n<1K"), (1e4, "1K<n<10K"), (1e5, "10K<n<100K"), (1e6, "100K<n<1M"),
                         (1e7, "1M<n<10M"), (1e8, "10M<n<100M")):
        if n < limit:
            return label
    return "100M<n<1B"


if __name__ == "__main__":
    sys.exit(main())
