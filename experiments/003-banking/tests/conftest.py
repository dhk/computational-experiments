from pathlib import Path

import duckdb
import pytest

from bankdata import pipeline, sample


@pytest.fixture(scope="session")
def built(tmp_path_factory) -> tuple[Path, list[dict]]:
    root = tmp_path_factory.mktemp("bank") / "data"
    sample.write_samples(root)
    return root, pipeline.rebuild(root)


@pytest.fixture(scope="session")
def root(built) -> Path:
    return built[0]


@pytest.fixture(scope="session")
def reports(built) -> list[dict]:
    return built[1]


@pytest.fixture
def q(root):
    """Run SQL with {root} substituted; returns a list of tuples."""
    def run(sql: str):
        return duckdb.sql(sql.format(root=root)).fetchall()
    return run
