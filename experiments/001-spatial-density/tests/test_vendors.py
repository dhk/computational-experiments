"""Vendor extension point (vendors/<name>/): manifests, the data boundary and the run output, on synthetic data."""

import json
import shutil
from pathlib import Path

import duckdb
import pyarrow.parquet as pq
import pytest

from fccasr import pipeline as asr_pipeline
from fccasr import sample as asr_sample
from fccasr import vendors
from fccasr.uls import pipeline as uls_pipeline
from fccasr.uls import sample as uls_sample


@pytest.fixture(scope="module")
def data(tmp_path_factory) -> Path:
    r = tmp_path_factory.mktemp("vendors") / "data"
    asr_sample.write_sample(r / "raw")
    asr_pipeline.rebuild(r)
    uls_sample.write_sample(uls_pipeline.paths(r)["raw"])
    uls_pipeline.rebuild(r)
    return r


def make_vendor(root: Path, name="acme", stage="gold", views=None, documents=("notes.md",), extra="") -> Path:
    folder = root / name
    (folder / "views").mkdir(parents=True)
    (folder / "notes.md").write_text("# Acme notes\n")
    views = views if views is not None else {"towers": "select count(*) as n from dim_structure"}
    view_yaml = "".join(f"  - name: {v}\n    sql: views/{v}.sql\n    description: test\n" for v in views)
    for v, sql in views.items():
        (folder / "views" / f"{v}.sql").write_text(sql)
    docs = "".join(f"  - {d}\n" for d in documents)
    (folder / "vendor.yml").write_text(
        f"name: {name}\ntitle: Test\nmaintainer: someone\nstage: {stage}\nlicence: CC-BY-4.0\n"
        f"documents:\n{docs}" + (f"views:\n{view_yaml}" if views else "") + extra)
    return folder


@pytest.mark.parametrize("name", vendors.available())
def test_every_vendor_in_the_repo_runs_on_synthetic_data(name, data, tmp_path):
    r = vendors.run(name, data, tmp_path / "out")
    dest = tmp_path / "out" / name
    assert (dest / "GUIDELINES.md").read_text() == vendors.GUIDELINES.read_text()
    assert json.loads((dest / "run.json").read_text())["vendor"]["name"] == name
    for v in r["views"]:
        assert pq.read_metadata(dest / v["file"]).num_rows == v["rows"]


def test_the_example_vendor_copies_its_documents_byte_for_byte(data, tmp_path):
    vendors.run("example-backhaul", data, tmp_path / "out")
    src = vendors.VENDORS / "example-backhaul"
    for f in ("context.md", "ontology.ttl"):
        assert (tmp_path / "out" / "example-backhaul" / "docs" / f).read_bytes() == (src / f).read_bytes()


def test_run_record_names_snapshots_inputs_and_hashes(data, tmp_path):
    root = tmp_path / "vendors"
    make_vendor(root)
    r = vendors.run("acme", data, tmp_path / "out", vendors_root=root)
    assert r["snapshots"]["asr"] == "2026-11-29" and r["inputs"] == {"dim_structure": {"layer": "gold", "rows": 4}}
    assert len(r["views"][0]["sha256"]) == 64 and r["documents"][0]["file"] == "docs/notes.md"


def test_gold_vendors_cannot_see_silver_and_nobody_sees_bronze(data, tmp_path):
    root = tmp_path / "vendors"
    make_vendor(root, "silverless", views={"v": "select count(*) as n from owner_history_scd2"})
    with pytest.raises(SystemExit, match="owner_history_scd2"):
        vendors.run("silverless", data, tmp_path / "o1", vendors_root=root)
    make_vendor(root, "silverful", stage="silver", views={"v": "select count(*) as n from owner_history_scd2"})
    assert vendors.run("silverful", data, tmp_path / "o2", vendors_root=root)["views"][0]["rows"] == 1
    bronze = next((data / "bronze").rglob("*.parquet"))
    make_vendor(root, "reader", stage="silver", views={"v": f"select * from read_parquet('{bronze}')"})
    with pytest.raises(SystemExit, match="(?i)permission"):
        vendors.run("reader", data, tmp_path / "o3", vendors_root=root)


@pytest.mark.parametrize("sql", ["copy (select 1) to '/tmp/x.csv'", "select 1; select 2",
                                 "create table t as select 1", "set enable_external_access = true",
                                 "attach '/tmp/x.db'", "install httpfs"])
def test_a_view_must_be_one_select(sql, data, tmp_path):
    root = tmp_path / "vendors"
    make_vendor(root, views={"v": sql})
    with pytest.raises(SystemExit, match="one select"):
        vendors.check(["acme"], vendors_root=root)


def test_the_sandbox_cannot_be_unlocked_or_reach_other_files(data, tmp_path):
    tables = vendors.inputs(data, "gold")
    con = vendors._sandbox(tables)
    assert con.sql("select count(*) from dim_structure").fetchone()[0] == 4
    for sql in ("set enable_external_access = true", "select * from read_csv('/etc/passwd')",
                f"select * from '{next((data / 'bronze').rglob('*.parquet'))}'", "load httpfs"):
        with pytest.raises(duckdb.Error):
            con.sql(sql).fetchall()


@pytest.mark.parametrize("problem,kwargs,extra", [
    ("name must equal the folder name", {"name": "Bad Name"}, ""),
    ("stage must be one of", {"stage": "bronze"}, ""),
    ("inside the vendor folder", {"documents": ("../escape.md",)}, ""),
    ("unknown keys", {}, "secret: 1\n"),
    ("at least one document or one view", {"views": {}, "documents": ()}, ""),
])
def test_manifest_problems_are_reported(problem, kwargs, extra, tmp_path):
    root = tmp_path / "vendors"
    name = kwargs.pop("name", "acme")
    folder = make_vendor(root, name=name, extra=extra, **kwargs)
    if name != "acme":  # keep the folder name valid so only the manifest is wrong
        folder = folder.rename(root / "acme")
    (root / "escape.md").write_text("outside")
    with pytest.raises(SystemExit, match=problem):
        vendors.load(folder)


def test_a_view_cannot_shadow_an_input_table(data, tmp_path):
    root = tmp_path / "vendors"
    make_vendor(root, views={"dim_structure": "select 1 as x"})
    with pytest.raises(SystemExit, match="hide input tables"):
        vendors.run("acme", data, tmp_path / "out", vendors_root=root)


def test_inputs_that_could_expose_a_person_stop_the_run(data, tmp_path):
    bad = tmp_path / "data"
    shutil.copytree(data / "gold", bad / "gold")
    shutil.copytree(data / "uls" / "gold", bad / "uls" / "gold")
    owners = bad / "gold" / "dim_owner.parquet"
    duckdb.sql(f"""copy (select * replace (case when nullif(trim(entity_type_code), '') is null
                         or entity_type_code = 'I' then 'A Person' else entity_name end as entity_name)
                   from '{owners}') to '{tmp_path / "o.parquet"}' (format parquet)""")
    shutil.move(tmp_path / "o.parquet", owners)
    root = tmp_path / "vendors"
    make_vendor(root)
    with pytest.raises(SystemExit, match="could expose people"):
        vendors.run("acme", bad, tmp_path / "out", vendors_root=root)


def test_the_withheld_flag_decides_where_a_table_has_one(tmp_path):
    # PR 84: an Individual filer who also files as a business is published (flag false);
    # a name on a row whose flag is set is refused. With no flag, the type rule applies.
    con = duckdb.connect()
    con.execute("""create view dim_owner as select * from (values
        ('Acme Towers', 'I', false), (null, 'I', true), (null, null, true))
        t(entity_name, entity_type_code, name_withheld)""")
    assert vendors.privacy_problems(con, {"dim_owner": ("gold", [])}) == []
    con.execute("""create or replace view dim_owner as select * from (values
        ('A Person', 'I', true)) t(entity_name, entity_type_code, name_withheld)""")
    assert vendors.privacy_problems(con, {"dim_owner": ("gold", [])}) == [
        "dim_owner shows 1 names on rows whose name is withheld"]
    con.execute("""create or replace view uls_en as select * from (values
        ('A Person', 'I')) t(entity_name, applicant_type_code)""")
    assert vendors.privacy_problems(con, {"uls_en": ("silver", [])}) == [
        "uls_en shows 1 names where the type is Individual or not given"]


def test_an_attention_line_follows_its_name(tmp_path):
    con = duckdb.connect()
    con.execute("""create view uls_en as select * from (values
        ('Acme', 'Attn Ops', false), (null, null, true)) t(entity_name, attention_line, name_withheld)""")
    assert vendors.privacy_problems(con, {"uls_en": ("silver", [])}) == []
    con.execute("""create or replace view uls_en as select * from (values
        (null, 'Attn Someone', true)) t(entity_name, attention_line, name_withheld)""")
    assert vendors.privacy_problems(con, {"uls_en": ("silver", [])}) == [
        "uls_en.attention_line is set on 1 rows whose name is withheld"]
    con.execute("create or replace view reg_en as select 'Attn' as attention")
    assert vendors.privacy_problems(con, {"reg_en": ("silver", [])}) == [
        "reg_en has contact columns ['attention']"]
