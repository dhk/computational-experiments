from datetime import date
from pathlib import Path

import pyarrow as pa
import pytest

from ndcx import bigquery

DDL_DIR = Path(__file__).resolve().parents[1] / "bigquery" / "ddl"
SCHEMA_DIR = Path(__file__).resolve().parents[1] / "bigquery" / "schemas"


@pytest.fixture(scope="module")
def schemas():
    return bigquery.sample_schemas()


def test_checked_in_ddl_matches_pipeline_output(schemas):
    rendered = bigquery.render_ddl("computational-experiments", schemas)
    for layer, sql in rendered.items():
        assert (DDL_DIR / f"{layer}.sql").read_text() == sql, f"run `uv run ndcx ddl` ({layer})"


def test_checked_in_definitions_match_pipeline_output(schemas):
    for layer, text in bigquery.render_definitions(schemas).items():
        assert (SCHEMA_DIR / f"{layer}.json").read_text() == text, f"run `uv run ndcx ddl` ({layer})"


def test_every_column_has_a_description(schemas):
    missing = [f"{layer}.{t}.{f.name}" for layer, tables in schemas.items() for t, s in tables.items()
               for f in s if not bigquery.describe(layer, t, f.name)]
    assert not missing, missing
    defs = bigquery.load_definitions(SCHEMA_DIR)
    assert all(len(f["description"]) <= 1024 for d in defs.values() for t in d.values() for f in t["fields"])


def _live(fields, description="old"):
    return {"description": description, "schema": {"fields": fields}}


WANT = {"description": "Packages.", "fields": [
    {"name": "ndc11", "type": "STRING", "mode": "NULLABLE", "description": "Package NDC."},
    {"name": "price", "type": "NUMERIC", "mode": "NULLABLE", "description": "Price."},
]}


def test_delta_is_empty_when_bigquery_matches_the_definition():
    live = _live([dict(f) for f in WANT["fields"]], description="Packages.")
    assert bigquery.table_delta(WANT, live) == {}


def test_delta_adds_and_describes_but_never_drops_or_retypes():
    live = _live([{"name": "ndc11", "type": "STRING", "mode": "NULLABLE"},
                  {"name": "legacy", "type": "INTEGER", "mode": "NULLABLE", "description": "x"}])
    delta = bigquery.table_delta(WANT, live)
    assert delta == {"add": ["price"], "describe": ["ndc11"], "unexpected": ["legacy"], "table_description": True}
    merged = bigquery.merged_schema(WANT, live)
    assert [f["name"] for f in merged] == ["ndc11", "legacy", "price"]  # live order kept, nothing dropped
    assert merged[0]["description"] == "Package NDC." and merged[1]["description"] == "x"
    retyped = _live([{"name": "ndc11", "type": "INTEGER", "mode": "NULLABLE", "description": "Package NDC."},
                     dict(WANT["fields"][1])], description="Packages.")
    assert bigquery.table_delta(WANT, retyped) == {"retype": ["ndc11: INTEGER -> STRING"]}
    assert bigquery.table_delta(WANT, None) == {"create": True}


def test_sync_reads_bigquery_and_prints_only_the_differences(capsys):
    defs = bigquery.load_definitions(SCHEMA_DIR)

    def show(project, dataset, table):
        layer = {v: k for k, v in bigquery.DATASETS.items()}[dataset]
        if table in bigquery.CURRENT_VIEWS:
            return _view(project, table)
        want = defs[layer][table]
        if table == "dim_date":
            return None  # missing: created from the DDL
        if table == "dim_labeler":  # loaded with --replace: descriptions gone
            return _live([{k: v for k, v in f.items() if k != "description"} for f in want["fields"]],
                         want["description"])
        return _live([dict(f) for f in want["fields"]], want["description"])

    report = bigquery.sync(SCHEMA_DIR, DDL_DIR, execute=False, show=show)
    assert set(report) == {"ndc.dim_date", "ndc.dim_labeler"}
    assert report["ndc.dim_date"] == {"create": True}
    assert set(report["ndc.dim_labeler"]) == {"describe"}
    out = capsys.readouterr().out
    assert "update computational-experiments:ndc.dim_labeler" in out
    assert "gold.sql" in out and "bronze.sql" not in out
    assert " mk " not in out and "GRANT" not in out


def _view(project, view):
    return {"description": bigquery.view_description(view), "view": {"query": bigquery.view_query(project, view)},
            "schema": {"fields": bigquery.view_columns(view)}}


def test_checked_in_view_ddl_matches():
    assert (DDL_DIR / "gold_views.sql").read_text() == bigquery.render_view_ddl(), "run `uv run ndcx ddl`"


def test_every_scd2_gold_table_has_a_current_view():
    gold = bigquery.load_definitions(SCHEMA_DIR)["gold"]
    scd2 = {t for t, d in gold.items() if "is_current" in {f["name"] for f in d["fields"]}}
    assert set(bigquery.CURRENT_VIEWS.values()) == scd2 | {"fact_package_snapshot"}
    assert not set(bigquery.CURRENT_VIEWS) & set(gold)


def test_views_describe_every_column_and_notice_a_lost_description():
    for view in bigquery.CURRENT_VIEWS:
        cols = bigquery.view_columns(view)
        assert cols and all(c["description"] for c in cols), view
        assert "*" not in bigquery.view_query("p", view)
    live = _view(bigquery.DEFAULT_PROJECT, "dim_package_current")
    assert bigquery.view_delta(bigquery.DEFAULT_PROJECT, "dim_package_current", live) == {}
    live["schema"]["fields"][0] = {"name": "package_sk"}
    assert bigquery.view_delta(bigquery.DEFAULT_PROJECT, "dim_package_current", live) == {"describe": ["package_sk"]}


def test_sync_creates_missing_views_and_never_replaces_a_table(capsys):
    defs = bigquery.load_definitions(SCHEMA_DIR)

    def show(project, dataset, table):
        if table == "dim_package_current":
            return None
        if table == "dim_product_current":
            return {"description": "", "schema": {"fields": []}}  # a table in the way
        if table in bigquery.CURRENT_VIEWS:
            return _view(project, table)
        want = defs["gold"][table]
        return _live([dict(f) for f in want["fields"]], want["description"])

    report = bigquery.sync(SCHEMA_DIR, DDL_DIR, execute=False, layers=("gold",), show=show)
    assert report["ndc.dim_package_current"] == {"create": True}
    assert "unexpected" in report["ndc.dim_product_current"]
    out = capsys.readouterr().out
    assert "VIEW `computational-experiments.ndc.dim_package_current`" in out
    assert "VIEW `computational-experiments.ndc.dim_product_current`" not in out
    assert "GRANT" not in out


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
    for layer in ("silver", "gold"):
        assert "CHANGELOG.md" in bigquery.DATASET_DESCRIPTIONS[layer]
    assert "CHANGELOG.md" not in bigquery.DATASET_DESCRIPTIONS["bronze"]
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
