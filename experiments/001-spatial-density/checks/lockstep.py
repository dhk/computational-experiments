"""Compare BigQuery row counts with Parquet row counts, table by table.

    uv run python checks/lockstep.py --parquet <folder> [--parquet <folder> ...] \
        [--project computational-experiments] [--dataset fcc_wireless]

Read-only. For every Parquet file under each --parquet folder (searched
recursively), it reads the row count from the file's footer and compares it with
the row count BigQuery reports for the table of the same name in --dataset
(`__TABLES__`, via the `bq` command, so it needs `gcloud auth login`). Point it at
the local gold folders before loading, at the Hugging Face staging folder before
uploading, and at a fresh download of the Hugging Face revision after uploading.

It prints one line per table and exits 1 if any count differs or a table is
missing on either side. It reads only counts, never rows.

This is an interim check until #66's release manifest and parity gate land.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import pyarrow.parquet as pq

# Per-snapshot files (<table>/<date>/data.parquet, ULS bronze family files) hold one
# partition, while BigQuery counts every partition, so they are skipped. Whole tables
# (gold, cumulative silver, the Hugging Face files) are compared.
PARTITION_FILE_STEMS = {"data", "micro"}


def bigquery_counts(project: str, dataset: str) -> dict[str, int]:
    sql = f"select table_id, row_count from `{project}.{dataset}.__TABLES__` where type = 1"
    out = subprocess.run(["bq", f"--project_id={project}", "query", "--use_legacy_sql=false",
                          "--format=json", "--max_rows=10000", sql],
                         check=True, capture_output=True, text=True).stdout
    return {r["table_id"]: int(r["row_count"]) for r in json.loads(out)}


def parquet_counts(folders: list[Path]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for folder in folders:
        for f in sorted(folder.rglob("*.parquet")):
            if f.stem in PARTITION_FILE_STEMS:  # one snapshot of a partitioned table: not comparable
                continue
            if f.stem in counts:
                sys.exit(f"two Parquet files are named {f.stem}; give one folder per copy")
            counts[f.stem] = pq.read_metadata(f).num_rows
    return counts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--parquet", type=Path, action="append", required=True)
    ap.add_argument("--project", default="computational-experiments")
    ap.add_argument("--dataset", default="fcc_wireless")
    a = ap.parse_args()
    local = parquet_counts(a.parquet)
    if not local:
        sys.exit("no Parquet files found")
    remote = bigquery_counts(a.project, a.dataset)
    bad = 0
    print(f"{'table':<34} {'bigquery':>14} {'parquet':>14}  result")
    for t in sorted(local):
        b, p = remote.get(t), local[t]
        ok = b == p
        bad += not ok
        print(f"{t:<34} {'missing' if b is None else f'{b:,}':>14} {p:>14,}  {'ok' if ok else 'DIFFERS'}")
    print(f"{'ok' if not bad else 'NOT IN LOCK STEP'}: {len(local) - bad} of {len(local)} tables match "
          f"{a.project}.{a.dataset}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
