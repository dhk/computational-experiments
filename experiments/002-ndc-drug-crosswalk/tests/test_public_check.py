"""Retention and the public-readiness check, with BigQuery faked: nothing here touches Google Cloud."""

import re
from datetime import date

import pytest

from ndcx import bigquery, cli

SNAP = date(2026, 11, 29)
SCHEMA_DIR = bigquery.Path(bigquery.__file__).resolve().parents[2] / "bigquery" / "schemas"


class FakeBQ:
    """Answers the three queries the check runs, from what the test sets."""

    def __init__(self, counts, cpt=None, expiring=None):
        self.counts, self.cpt, self.expiring, self.sql = counts, cpt or {}, expiring or [], []

    def query(self, project, sql):
        self.sql.append(sql)
        if "row_count" in sql:
            names = re.findall(r"SELECT '([^']+)' AS table_name, COUNT\(\*\)", sql)
            return [{"table_name": n, "row_count": str(self.counts[n])} for n in names if n in self.counts]
        if "cpt_rows" in sql:
            names = re.findall(r"SELECT '([^']+)' AS table_name, COUNTIF", sql)
            return [{"table_name": n, "cpt_rows": str(self.cpt.get(n, 0))} for n in names]
        if "option_name" in sql:
            return self.expiring
        raise AssertionError(sql)


def _show_matching(project, dataset, table):
    defs = bigquery.load_definitions(SCHEMA_DIR)
    layer = {v: k for k, v in bigquery.DATASETS.items()}[dataset]
    if table in bigquery.CURRENT_VIEWS:
        return {"description": bigquery.view_description(table),
                "view": {"query": bigquery.view_query(project, table)},
                "schema": {"fields": bigquery.view_columns(table)}}
    want = defs[layer][table]
    return {"description": want["description"], "schema": {"fields": [dict(f) for f in want["fields"]]}}


def _private(project, dataset):
    return [{"role": "OWNER", "userByEmail": "owner@example.com"}]


def _check(built, bq, access=_private, show=_show_matching):
    lines = []
    problems = bigquery.public_check(built, SNAP, query=bq.query, show=show, access=access, out=lines.append)
    return problems, lines


def test_ready_when_bigquery_matches_the_build(built):
    bq = FakeBQ(bigquery.local_counts(built, SNAP))
    problems, lines = _check(built, bq)
    assert problems == []
    assert lines[-1].startswith("READY")
    # Every statement it ran was a read.
    for sql in bq.sql:
        assert re.match(r"\s*SELECT", sql) and not re.search(r"\b(ALTER|GRANT|DELETE|INSERT|UPDATE|DROP)\b", sql)


def test_per_snapshot_tables_count_one_partition_and_gold_counts_whole(built):
    sql = bigquery.count_query("p", ["ndc_silver.package", "ndc.dim_package", "ndc_bronze.fda_ndc_product"], SNAP)
    assert "`p.ndc_silver.package` WHERE snapshot_date = DATE '2026-11-29'" in sql
    assert "`p.ndc_bronze.fda_ndc_product` WHERE snapshot_date" in sql
    assert re.search(r"`p\.ndc\.dim_package`$", sql, re.MULTILINE)


def test_a_row_count_mismatch_blocks(built):
    counts = bigquery.local_counts(built, SNAP)
    counts["ndc.dim_package"] += 1
    problems, _ = _check(built, FakeBQ(counts))
    assert any(p.startswith("row count ndc.dim_package") for p in problems)


def test_cpt_codes_in_a_public_table_block(built):
    bq = FakeBQ(bigquery.local_counts(built, SNAP), cpt={"ndc.fact_asp_payment_limit": 3})
    problems, _ = _check(built, bq)
    assert problems == ["CPT: ndc.fact_asp_payment_limit has 3 CPT-shaped code(s)"]


def test_cpt_query_covers_every_public_code_column_and_never_bronze():
    sql = bigquery.cpt_query("p", bigquery.load_definitions(SCHEMA_DIR))
    for t in ("ndc_silver.asp_payment_limit", "ndc_silver.asp_ndc_hcpcs", "ndc_silver.hcpcs_history",
              "ndc_silver.ndc_hcpcs_history", "ndc.dim_hcpcs", "ndc.bridge_ndc_hcpcs",
              "ndc.fact_asp_payment_limit", "ndc.ndc_wide", "ndc_silver.rejects"):
        assert f"'{t}'" in sql
    assert "ndc_bronze" not in sql
    assert "reason = 'cpt_withheld' AND value IS NOT NULL" in sql


def test_listed_codes_pattern_matches_cpt_inside_a_list():
    listed = "(^|; )" + r"[0-9]{4}[0-9AFMTU]" + "(;|$)"
    assert re.search(listed, "J1234; 99213")
    assert re.search(listed, "0001U")
    assert not re.search(listed, "J1234; Q5101")


def test_public_bronze_and_expiry_and_drift_each_block(built):
    def bronze_public(project, dataset):
        return [{"role": "READER", "specialGroup": "allAuthenticatedUsers"}] if dataset == "ndc_bronze" else []

    def drifted(project, dataset, table):
        live = _show_matching(project, dataset, table)
        if table == "dim_labeler":
            live["description"] = "stale"
        return live

    bq = FakeBQ(bigquery.local_counts(built, SNAP),
                expiring=[{"dataset": "ndc", "table_name": "", "option_name": "default_partition_expiration_days",
                           "option_value": "60.0"}])
    problems, _ = _check(built, bq, access=bronze_public, show=drifted)
    assert any(p.startswith("ndc_bronze is readable by the public") for p in problems)
    assert any(p.startswith("expires: ndc.(dataset default)") for p in problems)
    assert any(p.startswith("definition ndc.dim_labeler") for p in problems)


def test_retention_dry_run_prints_and_changes_nothing(capsys):
    rows = [{"dataset": "ndc", "table_name": "", "option_name": "default_partition_expiration_days",
             "option_value": "60.0"},
            {"dataset": "ndc", "table_name": "fact_nadac_price", "option_name": "partition_expiration_days",
             "option_value": "60.0"}]
    ran = []
    rc = bigquery.retention("p", query=lambda p, s: rows, runner=lambda *a, **k: ran.append(a))
    out = capsys.readouterr().out
    assert rc == 0 and ran == []
    assert "ALTER SCHEMA `p.ndc` SET OPTIONS (default_partition_expiration_days = NULL)" in out
    assert "ALTER TABLE `p.ndc.fact_nadac_price` SET OPTIONS (partition_expiration_days = NULL)" in out
    assert bigquery.retention("p", check=True, query=lambda p, s: rows) == 1
    assert bigquery.retention("p", check=True, query=lambda p, s: []) == 0


def test_retention_execute_clears_then_rereads():
    calls = iter([[{"dataset": "ndc_silver", "table_name": "", "option_name": "default_table_expiration_days",
                    "option_value": "60.0"}], []])
    ran = []
    rc = bigquery.retention("p", execute=True, query=lambda p, s: next(calls),
                            runner=lambda cmd, check: ran.append(cmd[-1]))
    assert rc == 0
    assert ran == ["ALTER SCHEMA `p.ndc_silver` SET OPTIONS (default_table_expiration_days = NULL)"]


def test_dataset_commands_clear_default_expiry():
    cmds = bigquery.dataset_commands("p", create=True)
    sql = [c[-1] for c in cmds if "query" in c]
    assert len(sql) == 3 and all("default_partition_expiration_days = NULL" in s for s in sql)


def test_bq_public_execute_needs_a_snapshot_and_a_clean_check(built, monkeypatch):
    granted = []
    monkeypatch.setattr(bigquery, "run", lambda cmds, execute=False: granted.append((cmds, execute)))
    with pytest.raises(SystemExit, match="needs --snapshot"):
        cli.main(["--data", str(built), "bq-public", "--execute"])
    monkeypatch.setattr(bigquery, "public_check", lambda *a, **k: ["row count ndc.dim_package: local 1, BigQuery 2"])
    with pytest.raises(SystemExit, match="not granting"):
        cli.main(["--data", str(built), "bq-public", "--execute", "--snapshot", "2026-11-29"])
    assert granted == []
    monkeypatch.setattr(bigquery, "public_check", lambda *a, **k: [])
    cli.main(["--data", str(built), "bq-public", "--execute", "--snapshot", "2026-11-29"])
    assert granted and granted[0][1] is True
    # A dry run and a revoke never need the check.
    monkeypatch.setattr(bigquery, "public_check", lambda *a, **k: pytest.fail("checked"))
    cli.main(["--data", str(built), "bq-public"])
    cli.main(["--data", str(built), "bq-public", "--revoke", "--execute"])
