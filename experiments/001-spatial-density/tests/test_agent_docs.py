"""The agent documentation layer (llms.txt, agents/CONTEXT.md, agents/semantics.json), on synthetic data."""

import json
import re
import shutil
from pathlib import Path

import pyarrow.parquet as pq
import pytest
import yaml

from fccasr import agent_docs, bigquery, huggingface, release_text
from fccasr import pipeline as asr_pipeline
from fccasr import sample as asr_sample
from fccasr.uls import bigquery as uls_bq
from fccasr.uls import pipeline as uls_pipeline
from fccasr.uls import sample as uls_sample

REPO = "example/fcc-wireless"
TAG = "snapshot-2026-11-29"


@pytest.fixture(scope="module")
def data(tmp_path_factory) -> Path:
    r = tmp_path_factory.mktemp("agents") / "data"
    asr_sample.write_sample(r / "raw")
    asr_pipeline.rebuild(r)
    uls_sample.write_sample(uls_pipeline.paths(r)["raw"])
    uls_pipeline.rebuild(r)
    return r


@pytest.fixture(scope="module")
def staged(data, tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("agents-out") / "out"
    huggingface.stage(data, out, REPO)
    return out


def test_stage_writes_the_three_agent_files(staged):
    for f in agent_docs.FILES:
        assert (staged / f).is_file() and (staged / f).stat().st_size > 0, f


def test_llms_txt_has_the_llmstxt_org_shape_and_pinned_links(staged):
    text = (staged / "llms.txt").read_text()
    lines = text.splitlines()
    assert lines[0].startswith("# ") and lines[2].startswith("> ")
    assert [h for h in lines if h.startswith("## ")] == ["## Context", "## Data", "## Optional"]
    links = re.findall(r"\]\((https://[^)]+)\)", text)
    hf = [u for u in links if "huggingface.co" in u]
    assert hf and all(f"/resolve/{TAG}/" in u for u in hf)
    # Every data link is a staged file.
    for u in hf:
        rel = u.split(f"/resolve/{TAG}/", 1)[1]
        assert (staged / rel).exists(), rel


def test_every_rule_reaches_llms_txt_context_and_json(staged):
    spec = release_text.load()
    llms, ctx = (staged / "llms.txt").read_text(), (staged / "agents" / "CONTEXT.md").read_text()
    sem = json.loads((staged / "agents" / "semantics.json").read_text())
    for rule in spec["agents"]["rules"]:
        md = " ".join(rule.split())
        assert md in llms and md in ctx
        assert release_text.plain(rule) in sem["rules"]


def test_semantics_json_matches_the_files_and_the_column_text(staged):
    sem = json.loads((staged / "agents" / "semantics.json").read_text())
    assert sem["format"] == agent_docs.FORMAT and sem["release"]["tag"] == TAG
    assert set(sem["tables"]) == set(huggingface.ASR_TABLES + huggingface.ULS_TABLES)
    for name, t in sem["tables"].items():
        group = "uls" if name.startswith("uls_") else "asr"
        f = staged / "data" / group / f"{name}.parquet"
        assert [c["name"] for c in t["columns"]] == pq.read_schema(f).names
        assert t["rows"] == pq.read_metadata(f).num_rows
        assert all(c["description"] == huggingface.describe(name, c["name"]) for c in t["columns"])
        assert t["primary_key"] and set(t["primary_key"]) <= {c["name"] for c in t["columns"]}


def test_table_notes_are_the_same_on_card_bigquery_and_agent_files(staged):
    card = (staged / "README.md").read_text()
    ctx = (staged / "agents" / "CONTEXT.md").read_text()
    sem = json.loads((staged / "agents" / "semantics.json").read_text())
    for name in huggingface.ASR_TABLES + huggingface.ULS_TABLES:
        notes = release_text.table_notes(name)
        layer_desc = uls_bq.table_description if name.startswith("uls_") else bigquery.table_description
        for n in notes:
            assert f"- **Note:** {n}" in card and f"- **Note:** {n}" in ctx
            assert release_text.plain(n).replace('"', "'") in layer_desc("gold", name)
        assert sem["tables"][name]["notes"] == [release_text.plain(n) for n in notes]


def test_every_fact_table_note_says_to_filter_one_snapshot():
    for name in ("fact_registration_snapshot", "uls_bridge_structure_location", "uls_fact_antenna_snapshot",
                 "uls_fact_microwave_path"):
        assert any("snapshot_date" in n for n in release_text.table_notes(name)), name


def test_worked_questions_ran_and_their_results_are_published(staged):
    spec = release_text.load()
    sem = json.loads((staged / "agents" / "semantics.json").read_text())
    ctx = (staged / "agents" / "CONTEXT.md").read_text()
    assert [q["id"] for q in sem["questions"]] == [q["id"] for q in spec["agents"]["questions"]]
    for q in sem["questions"]:
        assert "{" not in q["sql"], q["id"]  # placeholders filled
        assert q["verified"]["release"] == TAG and q["verified"]["engine"].startswith("duckdb ")
        assert q["row_count"] >= len(q["rows"]) and q["sql"] in ctx
    by_id = {q["id"]: q for q in sem["questions"]}
    assert by_id["structures_by_status"]["row_count"] > 0
    assert by_id["owner_names_withheld"]["rows"]  # counts only, never names


def test_question_sql_stays_portable_between_duckdb_and_bigquery():
    # Written once for both engines: no DuckDB-only or BigQuery-only spellings.
    banned = re.compile(r"(::|\bilike\b|\bfilter\s*\(|\bqualify\b|\bmedian\b|\bcountif\b|\bsafe_|\bapprox_|"
                        r"read_parquet|`|\bstruct_pack\b|\blist_)", re.IGNORECASE)
    for q in release_text.load()["agents"]["questions"]:
        assert not banned.search(q["sql"]), q["id"]


def test_a_failing_question_stops_the_stage(data, tmp_path, monkeypatch):
    spec = yaml.safe_load(release_text.DATASET_YML.read_text())
    spec["agents"]["questions"].append({"id": "broken", "question": "?", "sql": "select nope from dim_structure"})
    monkeypatch.setattr(release_text, "load", lambda path=None: spec)
    with pytest.raises(SystemExit, match="broken"):
        huggingface.stage(data, tmp_path / "out", REPO)


def test_a_question_that_returns_a_name_column_is_refused(data, tmp_path, monkeypatch):
    spec = yaml.safe_load(release_text.DATASET_YML.read_text())
    spec["agents"]["questions"].append({"id": "names", "question": "?", "sql": "select entity_name from dim_owner"})
    monkeypatch.setattr(release_text, "load", lambda path=None: spec)
    with pytest.raises(SystemExit, match="entity_name"):
        huggingface.stage(data, tmp_path / "out", REPO)


def test_an_empty_table_is_described_but_not_linked(data, tmp_path):
    r = tmp_path / "data"
    shutil.copytree(data / "gold", r / "gold")
    shutil.copytree(data / "uls" / "gold", r / "uls" / "gold")
    change = r / "gold" / "fact_registration_change.parquet"
    pq.write_table(pq.read_table(change).slice(0, 0), change)
    huggingface.stage(r, tmp_path / "out", REPO)
    sem = json.loads((tmp_path / "out" / "agents" / "semantics.json").read_text())
    t = sem["tables"]["fact_registration_change"]
    assert not t["in_release"] and t["hugging_face_file"] is None and t["omitted_reason"]
    assert "fact_registration_change.parquet" not in (tmp_path / "out" / "llms.txt").read_text()
