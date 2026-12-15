from pathlib import Path

import duckdb
import pytest

from ndcx import dataroot, pipeline, sample


@pytest.fixture(scope="session")
def built(tmp_path_factory) -> Path:
    """Data root with both made-up snapshots built through every layer."""
    root = tmp_path_factory.mktemp("ndcx") / "data"
    sample.write_sample(root / "raw")
    dataroot.mark(root, "shared", execute=True, out=lambda *_: None)  # the CLI tests publish from it
    pipeline.rebuild(root)
    return root


@pytest.fixture
def q(built):
    con = duckdb.connect()

    def run(sql: str):
        return con.sql(sql.replace("$root", str(built))).fetchall()

    return run
