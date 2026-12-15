import os
from pathlib import Path

import duckdb
import pytest

from ndcx import dataroot, pipeline, sample


def pytest_configure(config):
    # Tests never read or write the real ~/.config/ndcx; tests that mark their own shared folder
    # point NDCX_CONFIG somewhere else with monkeypatch.
    import tempfile
    os.environ[dataroot.CONFIG_ENV] = str(Path(tempfile.mkdtemp(prefix="ndcx-config-")) / "shared-data.json")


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
