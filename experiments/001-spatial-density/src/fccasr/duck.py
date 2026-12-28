"""DuckDB connections that spill to disk, and Parquet writes that never pass through Python.

The ULS licence files are big enough that holding every table in memory as
Arrow ran a 15 GB machine out of memory. Tables built here live in DuckDB, which
keeps to ``memory_limit`` and spills the rest to ``temp_directory``.
"""

from __future__ import annotations

import os
from pathlib import Path

import duckdb

from . import memtrace

MEMORY_SHARE = 0.5  # of physical memory; DuckDB's own default is 0.8, too close for comfort


def _sql_str(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def connect(temp_dir: Path) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    temp_dir = Path(temp_dir)
    temp_dir.mkdir(parents=True, exist_ok=True)
    con.execute(f"set temp_directory = {_sql_str(str(temp_dir))}")
    try:
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        con.execute(f"set memory_limit = '{int(total * MEMORY_SHARE) // 2**20}MB'")
    except (ValueError, OSError, AttributeError):  # no sysconf (Windows): keep DuckDB's default
        pass
    memtrace.apply_limit(con)
    return con


def copy_to(con: duckdb.DuckDBPyConnection, sql: str, path: Path) -> int:
    """Write a query's rows to ``path`` (zstd Parquet, replaced atomically); returns the row count."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".parquet.tmp")
    con.execute(f"copy ({sql}) to {_sql_str(str(tmp))} (format parquet, compression zstd)")
    tmp.replace(path)
    return con.sql(f"select count(*) from read_parquet({_sql_str(str(path))})").fetchone()[0]
