import json
import re
from pathlib import Path

from fccasr import bigquery, columns
from fccasr.schema import CODE_TABLES, LAYOUTS
from fccasr.silver import BRONZE_ONLY

EXP = Path(__file__).resolve().parents[1]


def _ddl_columns():
    for layer in ("bronze", "silver", "gold"):
        sql = (EXP / "bigquery" / "ddl" / f"{layer}.sql").read_text()
        for table, body in re.findall(r"\.(\w+)` \(\n(.*?)\n\)", sql, re.S):
            for name in re.findall(r"^  `(\w+)`", body, re.M):
                yield layer, table, name


def test_every_column_has_a_description_within_bigquerys_limit():
    cols = list(_ddl_columns())
    assert len(cols) > 300
    for layer, table, name in cols:
        d = columns.describe(layer, table, name)
        assert d.strip(), (layer, table, name)
        assert len(d) <= columns.MAX_DESCRIPTION, (layer, table, name, len(d))


def test_every_ddl_column_carries_its_description():
    for layer in ("bronze", "silver", "gold"):
        sql = (EXP / "bigquery" / "ddl" / f"{layer}.sql").read_text()
        plain = re.findall(r"^  `\w+` \w+,?$", sql, re.M)
        assert not plain, plain[:3]


def test_every_source_field_names_its_fcc_data_element():
    spec = columns.load()
    for rt, layout in LAYOUTS.items():
        table = {"DE": "det_de", "DP": "det_dp", "DR": "det_dr", "RS": "app_rs", "EC": "app_ec",
                 "AT": "app_at"}.get(rt, f"reg_{rt.lower()}")
        for f in layout:
            assert columns.entry(table, f.name, spec).get("fcc_name"), (rt, f.name)


def test_code_tables_cited_exist():
    spec = columns.load()
    scopes = [spec["columns"], *spec["record_types"].values(), *spec["tables"].values()]
    for scope in scopes:
        for name, e in scope.items():
            if "codes" in e:
                assert e["codes"] in CODE_TABLES, name


def test_contact_details_are_marked_private_and_only_in_bronze():
    for col in BRONZE_ONLY["EN"]:
        assert "private" in columns.describe("bronze", "reg_en", col)
        assert columns.entry("reg_en", col).get("private") is True
    silver = {(t, n) for layer, t, n in _ddl_columns() if layer != "bronze"}
    assert not {n for _, n in silver} & {"phone", "fax", "internet_address", "street_address", "po_box"}


def test_bronze_says_as_delivered_and_silver_does_not():
    assert columns.describe("bronze", "reg_ra", "date_issued").startswith("As delivered, text, a date")
    assert columns.describe("bronze", "reg_ra", "status_code").startswith("As delivered, text.")
    assert not columns.describe("silver", "reg_ra", "status_code").startswith("As delivered")
    assert not columns.describe("bronze", "reg_ra", "_line_number").startswith("As delivered")


def test_same_name_different_meaning_resolves_by_record_type_and_table():
    assert "attach" in columns.describe("silver", "app_at", "date")
    assert "history event" in columns.describe("silver", "reg_hs", "date")
    assert "Contact Type" in columns.describe("silver", "reg_en", "entity_type")
    assert "Meaning of entity_type_code" in columns.describe("gold", "dim_owner", "entity_type")


def test_checked_in_schema_files_and_dictionary_match(tmp_path):
    written = bigquery.write_ddl(tmp_path / "ddl", schema_dir=tmp_path / "schema",
                                 dictionary=tmp_path / "dict.md")
    assert (tmp_path / "dict.md").read_text() == (EXP / "docs" / "data-dictionary.md").read_text(), \
        "run `uv run fccasr ddl`"
    for p in (tmp_path / "schema").rglob("*.json"):
        rel = p.relative_to(tmp_path / "schema")
        assert p.read_text() == (EXP / "bigquery" / "schema" / rel).read_text(), rel
        fields = json.loads(p.read_text())
        assert all(f["description"] and f["mode"] == "NULLABLE" for f in fields)
    asr_files = [p for p in (EXP / "bigquery" / "schema").rglob("*.json") if not p.name.startswith("uls_")]
    assert len([w for w in written if w.suffix == ".json"]) == len(asr_files)  # ULS files: tests/test_uls.py


def test_describe_commands_update_every_table_once():
    cmds = bigquery.describe_commands()
    targets = [c[-1] for c in cmds]
    assert len(targets) == len(set(targets))
    assert "computational-experiments:fcc_wireless_bronze.reg_ra" in targets
    assert "computational-experiments:fcc_wireless.dim_owner" in targets
    assert all(c[2] == "update" and Path(c[-2].removeprefix("--schema=")).exists() for c in cmds)
