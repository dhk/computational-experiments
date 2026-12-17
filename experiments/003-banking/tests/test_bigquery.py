import re
from datetime import date
from pathlib import Path

import pyarrow as pa
import pytest

from bankdata import bigquery, columns
from bankdata.schema import CONTACT_PATTERNS

HERE = Path(__file__).resolve().parents[1]
DDL_DIR = HERE / "bigquery" / "ddl"
SCHEMA_DIR = HERE / "bigquery" / "schemas"


@pytest.fixture(scope="module")
def schemas():
    return bigquery.sample_schemas()


def test_checked_in_ddl_matches_pipeline_output(schemas):
    for layer, sql in bigquery.render_ddl("computational-experiments", schemas).items():
        assert (DDL_DIR / f"{layer}.sql").read_text() == sql, f"run `uv run bankdata ddl` ({layer})"


def test_checked_in_definitions_match_pipeline_output(schemas):
    for layer, text in bigquery.render_definitions(schemas).items():
        assert (SCHEMA_DIR / f"{layer}.json").read_text() == text, f"run `uv run bankdata ddl` ({layer})"


def test_every_column_has_a_description(schemas):
    defs = bigquery.definition_schemas(schemas)
    missing = [f"{layer}.{t}.{f.name}" for layer, tables in defs.items() for t, s in tables.items()
               for f in s if not columns.describe(layer, t, f.name)]
    assert not missing, missing
    loaded = bigquery.load_definitions(SCHEMA_DIR)
    assert all(len(f["description"]) <= 1024 for d in loaded.values() for t in d.values() for f in t["fields"])


def test_bronze_definitions_cover_what_the_sample_writes(schemas):
    # Bronze is defined from the published field lists; the sample writes a subset,
    # plus contact columns that exist only to test that silver drops them.
    for t, s in schemas["bronze"].items():
        defined = set(bigquery.bronze_schema(t).names)
        extra = [n for n in s.names if n not in defined]
        assert all(any(p in n for p in CONTACT_PATTERNS) for n in extra), (t, extra)
        for f in s:
            if f.name in defined:
                assert bigquery.bronze_schema(t).field(f.name).type == f.type, (t, f.name)


def _live(fields, description="old"):
    return {"description": description, "schema": {"fields": fields}}


WANT = {"description": "Entities.", "fields": [
    {"name": "id_rssd", "type": "INTEGER", "mode": "NULLABLE", "description": "RSSD ID."},
    {"name": "legal_name", "type": "STRING", "mode": "NULLABLE", "description": "Legal name."},
]}


def test_delta_is_empty_when_bigquery_matches_the_definition():
    live = _live([dict(f) for f in WANT["fields"]], description="Entities.")
    assert bigquery.table_delta(WANT, live) == {}


def test_delta_adds_and_describes_but_never_drops_or_retypes():
    live = _live([{"name": "id_rssd", "type": "INTEGER", "mode": "NULLABLE"},
                  {"name": "legacy", "type": "STRING", "mode": "NULLABLE", "description": "x"}])
    delta = bigquery.table_delta(WANT, live)
    assert delta == {"add": ["legal_name"], "describe": ["id_rssd"], "unexpected": ["legacy"],
                     "table_description": True}
    merged = bigquery.merged_schema(WANT, live)
    assert [f["name"] for f in merged] == ["id_rssd", "legacy", "legal_name"]  # live order kept, nothing dropped
    assert merged[0]["description"] == "RSSD ID." and merged[1]["description"] == "x"
    retyped = _live([{"name": "id_rssd", "type": "STRING", "mode": "NULLABLE", "description": "RSSD ID."},
                     dict(WANT["fields"][1])], description="Entities.")
    assert bigquery.table_delta(WANT, retyped) == {"retype": ["id_rssd: STRING -> INTEGER"]}
    assert bigquery.table_delta(WANT, None) == {"create": True}


def test_sync_reads_bigquery_and_prints_only_the_differences(capsys):
    defs = bigquery.load_definitions(SCHEMA_DIR)

    def show(project, dataset, table):
        layer = {v: k for k, v in bigquery.DATASETS.items()}[dataset]
        want = defs[layer][table]
        if table == "dim_date":
            return None  # missing: created from the DDL
        if table == "dim_entity":  # loaded with --replace: descriptions gone
            return _live([{k: v for k, v in f.items() if k != "description"} for f in want["fields"]],
                         want["description"])
        return _live([dict(f) for f in want["fields"]], want["description"])

    report = bigquery.sync(SCHEMA_DIR, DDL_DIR, execute=False, show=show)
    assert set(report) == {"banking.dim_date", "banking.dim_entity"}
    assert report["banking.dim_date"] == {"create": True}
    assert set(report["banking.dim_entity"]) == {"describe"}
    out = capsys.readouterr().out
    assert "update computational-experiments:banking.dim_entity" in out
    assert "gold.sql" in out and "bronze.sql" not in out
    assert " mk " not in out and "GRANT" not in out


def test_only_per_snapshot_tables_are_partitioned():
    for layer in ("bronze", "silver", "gold"):
        sql = (DDL_DIR / f"{layer}.sql").read_text()
        for stmt in [s for s in sql.split(");\n") if "CREATE TABLE" in s]:
            table = re.search(r"\.(\w+)` \(", stmt).group(1)
            assert ("PARTITION BY snapshot_date" in stmt) == bigquery.is_partitioned(layer, table), table
            assert "CLUSTER BY" not in stmt


def test_type_mapping():
    assert bigquery.bq_type(pa.date32()) == "DATE"
    assert bigquery.bq_type(pa.int32()) == "INT64"
    assert bigquery.bq_type(pa.float64()) == "FLOAT64"
    assert bigquery.bq_type(pa.bool_()) == "BOOL"


def test_load_commands_replace_one_partition_and_never_create_or_grant(root):
    cmds = bigquery.load_commands(root, date(2026, 8, 12))
    targets = [c[-2] for c in cmds]
    assert "computational-experiments:banking_bronze.attributes$20260812" in targets
    assert "computational-experiments:banking_silver.entity$20260812" in targets
    assert "computational-experiments:banking_silver.entity_history_scd2" in targets
    assert "computational-experiments:banking.fact_top_holder" in targets
    assert all(c[0] == "bq" and c[3] == "load" and "--replace" in c for c in cmds)
    adds = [c for c in cmds if "--schema_update_option=ALLOW_FIELD_ADDITION" in c]
    assert adds and all("banking_bronze." in c[-2] for c in adds)
    flat = " ".join(" ".join(c) for c in cmds)
    for forbidden in (" mk ", "iam", "allAuthenticatedUsers", "allUsers", "GRANT"):
        assert forbidden not in flat


def test_public_access_covers_silver_and_gold_only():
    sql = [c[-1] for c in bigquery.public_access_commands()]
    assert sql == [
        'GRANT `roles/bigquery.dataViewer` ON SCHEMA `computational-experiments.banking_silver` '
        'TO "specialGroup:allAuthenticatedUsers"',
        'GRANT `roles/bigquery.dataViewer` ON SCHEMA `computational-experiments.banking` '
        'TO "specialGroup:allAuthenticatedUsers"',
    ]
    revoke = [c[-1] for c in bigquery.public_access_commands(revoke=True)]
    assert all(s.startswith("REVOKE") and " FROM " in s and "bronze" not in s for s in revoke)


def test_public_datasets_carry_the_licence_and_credit():
    for layer in ("silver", "gold"):
        d = bigquery.DATASET_DESCRIPTIONS[layer]
        assert "CC BY 4.0" in d and "National Information Center" in d and "does not endorse" in d
    assert "Private" in bigquery.DATASET_DESCRIPTIONS["bronze"]
    assert "CC BY" not in bigquery.DATASET_DESCRIPTIONS["bronze"]


def test_no_column_uses_a_bigquery_reserved_prefix():
    # BigQuery renames columns with these prefixes on load:
    # https://cloud.google.com/bigquery/docs/schemas#column_names
    reserved = ("_table_", "_file_", "_partition", "_row_timestamp", "__root__", "_colidentifier",
                "_change_sequence_number", "_change_type", "_change_timestamp", "_field_")
    cols = [m.group(1) for f in DDL_DIR.glob("*.sql") for m in re.finditer(r"^  `([^`]+)`", f.read_text(), re.M)]
    assert cols
    bad = sorted({c for c in cols if c.lower().startswith(reserved)})
    assert not bad, bad


def test_cli_prints_without_running(root, capsys, monkeypatch):
    import subprocess

    from bankdata.cli import main

    def boom(*a, **k):
        raise AssertionError("a dry run must not run anything")
    monkeypatch.setattr(subprocess, "run", boom)
    main(["--data", str(root), "bq-load", "2026-08-12"])
    main(["datasets", "--create"])
    main(["bq-public"])
    out = capsys.readouterr().out
    assert out.startswith("bq ") and "20260812" in out and " mk --dataset" in out and "GRANT" in out
