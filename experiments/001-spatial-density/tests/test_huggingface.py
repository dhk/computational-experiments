"""Hugging Face staging and the shared dataset text (issues #65 and #67), on synthetic data."""

import re
import shutil
from pathlib import Path

import duckdb
import pyarrow.parquet as pq
import pytest
import yaml

from fccasr import bigquery, huggingface, release_text
from fccasr import pipeline as asr_pipeline
from fccasr import sample as asr_sample
from fccasr.uls import bigquery as uls_bq
from fccasr.uls import pipeline as uls_pipeline
from fccasr.uls import sample as uls_sample

REPO = "example/fcc-wireless"


@pytest.fixture(scope="module")
def data(tmp_path_factory) -> Path:
    r = tmp_path_factory.mktemp("hf") / "data"
    asr_sample.write_sample(r / "raw")
    asr_pipeline.rebuild(r)
    uls_sample.write_sample(uls_pipeline.paths(r)["raw"])
    uls_pipeline.rebuild(r)
    return r


@pytest.fixture(scope="module")
def one_snapshot(data, tmp_path_factory) -> Path:
    """The same gold, but with an empty change table, as in a first real release."""
    r = tmp_path_factory.mktemp("hf1") / "data"
    shutil.copytree(data / "gold", r / "gold")
    shutil.copytree(data / "uls" / "gold", r / "uls" / "gold")
    change = r / "gold" / "fact_registration_change.parquet"
    pq.write_table(pq.read_table(change).slice(0, 0), change)
    assert pq.read_metadata(change).num_rows == 0
    return r


def front_matter(card: str) -> dict:
    return yaml.safe_load(card.split("---\n")[1])


def test_stages_every_table_and_a_card_whose_configs_match_the_files(data, tmp_path):
    s = huggingface.stage(data, tmp_path / "out", REPO)
    card = (tmp_path / "out" / "README.md").read_text()
    meta = front_matter(card)
    assert meta["license"] == "cc-by-4.0" and {"tabular", "geospatial"} <= set(meta["tags"])
    configs = {c["config_name"]: c for c in meta["configs"]}
    assert set(configs) == {t.name for t in s.included} == set(huggingface.ASR_TABLES + huggingface.ULS_TABLES)
    assert [c for c in configs.values() if c.get("default")] == [configs["dim_structure"]]
    for t in s.included:
        [split] = configs[t.name]["data_files"]
        assert split["split"] == "train" and (tmp_path / "out" / split["path"]).exists()
        assert pq.read_metadata(tmp_path / "out" / split["path"]).num_rows == t.rows > 0
        assert f"| {t.rows:,} |" in card  # the inventory states each staged table's row count
    assert "{{" not in card
    assert 'revision="snapshot-2026-11-29"' in card


def test_a_table_with_no_rows_is_left_out_of_files_and_configs(one_snapshot, tmp_path):
    s = huggingface.stage(one_snapshot, tmp_path / "out", REPO)
    assert [t.name for t in s.omitted] == ["fact_registration_change"]
    assert not (tmp_path / "out" / "data" / "asr" / "fact_registration_change.parquet").exists()
    card = (tmp_path / "out" / "README.md").read_text()
    assert "fact_registration_change" not in {c["config_name"] for c in front_matter(card)["configs"]}
    assert "Not in this release: `fact_registration_change`" in card
    # Every staged file has rows, so no config hits the empty row group that datasets cannot read.
    for p in (tmp_path / "out" / "data").rglob("*.parquet"):
        md = pq.read_metadata(p)
        assert md.num_rows > 0 and all(md.row_group(i).num_rows > 0 for i in range(md.num_row_groups))


def test_refuses_to_stage_a_withheld_name(data, tmp_path):
    r = tmp_path / "data"
    shutil.copytree(data / "gold", r / "gold")
    shutil.copytree(data / "uls" / "gold", r / "uls" / "gold")
    owner = r / "gold" / "dim_owner.parquet"
    duckdb.sql(f"""copy (select * replace (coalesce(entity_name, 'A Person') as entity_name)
                         from '{owner}') to '{tmp_path}/o.parquet' (format parquet)""")
    shutil.move(tmp_path / "o.parquet", owner)
    with pytest.raises(SystemExit, match="dim_owner shows"):
        huggingface.stage(r, tmp_path / "out", REPO)
    assert not (tmp_path / "out" / "README.md").exists()


def test_the_duckdb_example_runs_on_the_staged_files(data, tmp_path):
    out = tmp_path / "out"
    huggingface.stage(data, out, REPO)
    card = (out / "README.md").read_text()
    sql = re.search(r"```sql\n(select .*?hf://.*?)```", card, re.S).group(1)
    local = sql.replace(f"hf://datasets/{REPO}@snapshot-2026-11-29/", f"{out}/")
    rows = duckdb.sql(local).fetchall()
    assert rows and sum(n for *_, n in rows) > 0


def test_card_column_tables_use_the_bigquery_descriptions(data, tmp_path):
    huggingface.stage(data, tmp_path / "out", REPO)
    card = (tmp_path / "out" / "README.md").read_text()
    for table, column, describe in (("dim_owner", "entity_name", bigquery.columns.describe),
                                    ("uls_fact_antenna_snapshot", "azimuth_code", uls_bq.columns.describe)):
        assert describe("gold", table, column).replace("|", "\\|") in card


def test_bigquery_and_card_share_the_dataset_and_table_text(data, tmp_path):
    huggingface.stage(data, tmp_path / "out", REPO)
    card = (tmp_path / "out" / "README.md").read_text()
    spec = release_text.load()
    for s in spec["sections"]:
        assert release_text.section_markdown(s) in card
        assert release_text.section_plain(s) in bigquery.DATASET_DESCRIPTIONS["gold"]
    for t in spec["tables"]:
        assert release_text.table_markdown(t) in card
        layer_desc = uls_bq.table_description if t.startswith("uls_") else bigquery.table_description
        assert layer_desc("gold", t) == release_text.table_description(t)
    assert set(spec["tables"]) == set(huggingface.ASR_TABLES + huggingface.ULS_TABLES)


def test_plain_text_drops_markdown():
    assert release_text.plain("See [the code](https://example.org/x) and `col`.") == \
        "See the code (https://example.org/x) and col."
    assert release_text.plain("[example.org/x](https://example.org/x)") == "example.org/x"


def test_primary_keys_are_unique_in_the_sample(data):
    spec = release_text.load()["tables"]
    for name, (_, path) in huggingface.gold_files(data).items():
        keys = ", ".join(spec[name]["primary_key"])
        n, d = duckdb.sql(f"select count(*), count(distinct ({keys})) from '{path}'").fetchone()
        assert n == d, name


def test_requires_bullets_show_only_when_their_columns_exist():
    limits = release_text.section("limitations")
    gated = [b for b in limits["bullets"] if isinstance(b, dict)]
    assert gated, "expected column-gated bullets in limitations"
    for b in gated:
        for ref in b["requires"]:
            table, _, column = ref.partition(".")
            assert column and (release_text.GOLD_SCHEMA_DIR / f"{table}.json").exists(), ref
    hidden = release_text.section_markdown(limits, lambda ref: False)
    shown = release_text.section_markdown(limits, lambda ref: True)
    assert "coordinate_status" not in hidden and "height_suspect" not in hidden
    assert "coordinate_status" in shown and "height_suspect" in shown
    assert len(release_text.bullets(limits, lambda ref: True)) == len(limits["bullets"])


def test_refuses_to_stage_without_the_withheld_flag(data, tmp_path):
    r = tmp_path / "data"
    shutil.copytree(data / "gold", r / "gold")
    shutil.copytree(data / "uls" / "gold", r / "uls" / "gold")
    lic = r / "uls" / "gold" / "uls_dim_licence.parquet"
    duckdb.sql(f"""copy (select * exclude (licensee_name_withheld) from '{lic}')
                   to '{tmp_path}/l.parquet' (format parquet)""")
    shutil.move(tmp_path / "l.parquet", lic)
    with pytest.raises(SystemExit, match="no licensee_name_withheld column"):
        huggingface.stage(r, tmp_path / "out", REPO)
