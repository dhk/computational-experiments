from datetime import date
from pathlib import Path

import pyarrow as pa

from fccasr import bigquery

DDL_DIR = Path(__file__).resolve().parents[1] / "bigquery" / "ddl"


def test_checked_in_ddl_matches_pipeline_output():
    rendered = bigquery.render_ddl("computational-experiments")
    for layer, sql in rendered.items():
        assert (DDL_DIR / f"{layer}.sql").read_text() == sql, f"run `python -m fccasr ddl` ({layer})"


def test_type_mapping():
    assert bigquery.bq_type(pa.decimal128(18, 1)) == "NUMERIC"
    assert bigquery.bq_type(pa.date32()) == "DATE"
    assert bigquery.bq_type(pa.int64()) == "INT64"


def test_load_commands_replace_one_partition_and_never_create_or_grant(built):
    cmds = bigquery.load_commands(built, date(2026, 11, 29))
    targets = [c[-2] for c in cmds]
    assert "computational-experiments:fcc_asr_bronze.reg_ra$20261129" in targets
    assert "computational-experiments:fcc_asr.fact_registration_snapshot" in targets
    assert all(c[3] == "load" and "--replace" in c for c in cmds)
    flat = " ".join(" ".join(c) for c in cmds)
    for forbidden in (" mk ", "iam", "allAuthenticatedUsers", "allUsers"):
        assert forbidden not in flat
