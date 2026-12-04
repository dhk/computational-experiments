from pathlib import Path

import duckdb
import pytest

from fccasr import pipeline, sample


@pytest.fixture(scope="session")
def built(tmp_path_factory) -> Path:
    """Data root with both synthetic snapshots built through every layer."""
    root = tmp_path_factory.mktemp("fccasr") / "data"
    sample.write_sample(root / "raw")
    pipeline.rebuild(root)
    return root


@pytest.fixture
def q(built):
    con = duckdb.connect()

    def run(sql: str):
        return con.sql(sql.replace("$root", str(built))).fetchall()

    return run
