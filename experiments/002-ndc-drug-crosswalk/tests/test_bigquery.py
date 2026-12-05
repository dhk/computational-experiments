from datetime import date
from pathlib import Path

import pyarrow as pa

from ndcx import bigquery

DDL_DIR = Path(__file__).resolve().parents[1] / "bigquery" / "ddl"


def test_checked_in_ddl_matches_pipeline_output():
    rendered = bigquery.render_ddl("computational-experiments")
    for layer, sql in rendered.items():
        assert (DDL_DIR / f"{layer}.sql").read_text() == sql, f"run `uv run ndcx ddl` ({layer})"


def test_type_mapping():
    assert bigquery.bq_type(pa.decimal128(18, 1)) == "NUMERIC"
    assert bigquery.bq_type(pa.date32()) == "DATE"
    assert bigquery.bq_type(pa.int64()) == "INT64"


def test_load_commands_replace_one_partition_and_never_create_or_grant(built):
    cmds = bigquery.load_commands(built, date(2026, 11, 29))
    targets = [c[-2] for c in cmds]
    assert "computational-experiments:ndc_bronze.fda_ndc_product$20261129" in targets
    assert "computational-experiments:ndc_silver.package_history" in targets
    assert "computational-experiments:ndc.fact_package_snapshot" in targets
    # The CMS files were absent from this snapshot, so nothing would overwrite their partitions.
    assert not any("cms_asp" in t for t in targets)
    assert all(c[3] == "load" and "--replace" in c for c in cmds)
    flat = " ".join(" ".join(c) for c in cmds)
    for forbidden in (" mk ", "iam", "allAuthenticatedUsers", "allUsers"):
        assert forbidden not in flat


def test_public_access_covers_silver_and_gold_only():
    cmds = bigquery.public_access_commands()
    sql = [c[-1] for c in cmds]
    assert sql == [
        'GRANT `roles/bigquery.dataViewer` ON SCHEMA `computational-experiments.ndc_silver` '
        'TO "specialGroup:allAuthenticatedUsers"',
        'GRANT `roles/bigquery.dataViewer` ON SCHEMA `computational-experiments.ndc` '
        'TO "specialGroup:allAuthenticatedUsers"',
    ]
    assert not any("bronze" in " ".join(c) for c in cmds)
    revoke = [c[-1] for c in bigquery.public_access_commands(revoke=True)]
    assert all(s.startswith("REVOKE") and " FROM " in s for s in revoke)


def test_public_datasets_carry_the_licence_and_credit():
    for layer in ("silver", "gold"):
        d = bigquery.DATASET_DESCRIPTIONS[layer]
        assert "CC BY 4.0" in d and "Food and Drug Administration" in d and "National Library of Medicine" in d
        assert "does not endorse" in d and "suppressed" in d
    assert "Private" in bigquery.DATASET_DESCRIPTIONS["bronze"]
    assert "CC BY" not in bigquery.DATASET_DESCRIPTIONS["bronze"]
    assert all(len(d) <= 16384 for d in bigquery.DATASET_DESCRIPTIONS.values())


def test_no_column_uses_a_bigquery_reserved_prefix():
    # BigQuery renames columns with these prefixes on load; "_field_" did it to
    # bronze's old "_field_count" (loaded as "_field_55"). Prefix list:
    # https://cloud.google.com/bigquery/docs/schemas#column_names
    reserved = ("_table_", "_file_", "_partition", "_row_timestamp", "__root__", "_colidentifier",
                "_change_sequence_number", "_change_type", "_change_timestamp", "_field_")
    import re
    from pathlib import Path
    ddl = Path(__file__).resolve().parents[1] / "bigquery" / "ddl"
    cols = [m.group(1) for f in ddl.glob("*.sql") for m in re.finditer(r"^  `([^`]+)`", f.read_text(), re.M)]
    assert cols
    bad = sorted({c for c in cols if c.lower().startswith(reserved)})
    assert not bad, bad
