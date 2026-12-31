import json
import shutil

import duckdb
import pyarrow.parquet as pq
import pytest

from ndcx import agent_docs, cli, huggingface, release_text
from ndcx.gold import GOLD_TABLES

SNAP = "2026-11-29"  # the later of the two made-up snapshots


@pytest.fixture
def gold_copy(built, tmp_path):
    """A data root holding a copy of the built gold layer, safe to change."""
    root = tmp_path / "data"
    shutil.copytree(built / "gold", root / "gold")
    return root


def _rewrite(path, sql):
    """Replace a Parquet file with the result of sql, where t is the file's rows."""
    con = duckdb.connect()
    con.sql(f"create table t as select * from read_parquet('{path}')")
    table = con.sql(sql).to_arrow_table()
    pq.write_table(table, path)


@pytest.fixture(scope="module")
def staged(built, tmp_path_factory):
    out = tmp_path_factory.mktemp("hf") / "stage"
    return huggingface.stage(built, out, SNAP, commit="abc123")


def test_every_gold_table_is_documented():
    assert set(release_text.TABLES) == set(GOLD_TABLES)
    for name, spec in release_text.TABLES.items():
        assert spec["grain"] and spec["joins"], name


def test_stage_writes_files_card_agent_docs_and_manifest(staged):
    out = staged.out
    assert {p.name for p in (out / "data").iterdir()} == {f"{t}.parquet" for t in GOLD_TABLES}
    for f in ("README.md", "release-manifest.json", *agent_docs.FILES):
        assert (out / f).is_file(), f
    m = json.loads((out / "release-manifest.json").read_text())
    assert m["snapshot"] == SNAP and m["tag"] == f"snapshot-{SNAP}" and m["transform_commit"] == "abc123"
    assert m["repo"] == "davehk/ndc-drug-crosswalk" and m["bigquery_dataset"] == "computational-experiments.ndc"
    for f in m["files"]:
        assert huggingface._sha256(out / f["path"]) == f["sha256"]
        assert pq.read_metadata(out / f["path"]).num_rows == f["rows"]


def test_card_is_filled_and_ndc_wide_is_the_default(staged):
    card = (staged.out / "README.md").read_text()
    assert "{{" not in card and "license: cc-by-4.0" in card
    assert "- config_name: ndc_wide\n  data_files:\n  - split: train\n    path: data/ndc_wide.parquet\n  default: true" in card
    assert card.count("default: true") == 1
    assert "National Library of Medicine" in card and "CPT-coded rows are withheld" in card
    # Column text comes from columns.py, the same as BigQuery's.
    assert "Medicaid utilisation cells under 11" in card or "suppresses counts under 11" in card
    assert "HCPCS Level II code. CPT codes are withheld" in card
    assert f"[changelog]({release_text.CHANGELOG_URL})" in card


def test_agent_files_pin_the_tag_and_every_question_ran(staged):
    sem = json.loads((staged.out / "agents" / "semantics.json").read_text())
    assert sem["format"] == "ndcx-agent-context" and sem["release"]["tag"] == f"snapshot-{SNAP}"
    assert [q["id"] for q in sem["questions"]] == [q["id"] for q in release_text.QUESTIONS]
    for q in sem["questions"]:
        assert q["row_count"] > 0, q["id"]  # the sample data exercises every question
        assert q["verified"]["release"] == f"snapshot-{SNAP}"
    for t in sem["tables"].values():
        assert all(c["description"] for c in t["columns"])
    llms = (staged.out / "llms.txt").read_text()
    assert f"/resolve/snapshot-{SNAP}/agents/CONTEXT.md" in llms
    ctx = (staged.out / "agents" / "CONTEXT.md").read_text()
    assert f"hf://datasets/davehk/ndc-drug-crosswalk@snapshot-{SNAP}/data/ndc_wide.parquet" in ctx


def test_agents_and_the_card_point_to_the_weekly_changes(staged):
    """Agents modelling change over time find the weekly pages, their CSVs and the counts series."""
    llms = (staged.out / "llms.txt").read_text()
    assert "## Weekly changes" in llms
    assert "https://drugs.dhk.io/changes/counts.csv" in llms and "https://drugs.dhk.io/changes.md" in llms
    assert "https://drugs.dhk.io/changes/<snapshot_date>.csv" in llms
    sem = json.loads((staged.out / "agents" / "semantics.json").read_text())
    assert sem["locations"]["weekly_changes"] == release_text.WEEKLY_CHANGES
    assert "https://drugs.dhk.io/changes/counts.csv" in (staged.out / "agents" / "CONTEXT.md").read_text()
    card = (staged.out / "README.md").read_text()
    assert "(https://drugs.dhk.io/changes/)" in card and "(https://drugs.dhk.io/changes/counts.csv)" in card


def test_refuses_a_snapshot_the_gold_files_do_not_end_on(built, tmp_path):
    with pytest.raises(SystemExit, match="latest snapshot is 2026-11-29, not 2026-11-22"):
        huggingface.stage(built, tmp_path / "out", "2026-11-22")
    assert not (tmp_path / "out").exists()


def test_refuses_a_folder_that_is_not_empty(built, tmp_path):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "x").write_text("x")
    with pytest.raises(SystemExit, match="not empty"):
        huggingface.stage(built, tmp_path / "out", SNAP)


def test_refuses_cpt_codes(gold_copy, tmp_path):
    p = gold_copy / "gold" / "ndc_wide.parquet"
    _rewrite(p, "select * replace ('J1234; 99213' as hcpcs_codes) from t")
    with pytest.raises(SystemExit, match=r"ndc_wide.hcpcs_codes holds 8 CPT-shaped"):
        huggingface.stage(gold_copy, tmp_path / "out", SNAP)
    assert not (tmp_path / "out").exists()


def test_refuses_a_documented_key_that_does_not_hold(gold_copy, tmp_path):
    p = gold_copy / "gold" / "fact_nadac_price.parquet"
    _rewrite(p, "select * from t union all (select * from t limit 1)")
    with pytest.raises(SystemExit, match=r"fact_nadac_price: documented key \(ndc11, effective_date\) has 1"):
        huggingface.stage(gold_copy, tmp_path / "out", SNAP)


def test_refuses_a_failing_question_before_writing(gold_copy, tmp_path, monkeypatch):
    bad = ({"id": "broken", "question": "?", "sql": "select nope from ndc_wide"},)
    monkeypatch.setattr(release_text, "QUESTIONS", bad)
    monkeypatch.setattr(agent_docs.run_questions, "__defaults__", (bad,))
    with pytest.raises(SystemExit, match="worked question broken failed"):
        huggingface.stage(gold_copy, tmp_path / "out", SNAP)
    assert not (tmp_path / "out").exists()


def test_empty_table_is_left_out_of_files_card_and_manifest(gold_copy, tmp_path):
    _rewrite(gold_copy / "gold" / "fact_package_change.parquet", "select * from t where false")
    s = huggingface.stage(gold_copy, tmp_path / "out", SNAP, commit=None)
    assert not (tmp_path / "out" / "data" / "fact_package_change.parquet").exists()
    card = (tmp_path / "out" / "README.md").read_text()
    assert "config_name: fact_package_change" not in card and "Not in this release: `fact_package_change`" in card
    m = json.loads((tmp_path / "out" / "release-manifest.json").read_text())
    assert m["omitted"] == [{"table": "fact_package_change", "reason": huggingface.EMPTY_REASON}]
    assert [t.name for t in s.omitted] == ["fact_package_change"]


class FakeHub:
    def __init__(self, stage_dir, change=None):
        m = json.loads((stage_dir / "release-manifest.json").read_text())
        self.files = {f["path"]: {"type": "file", "path": f["path"], "lfs": {"oid": f["sha256"]}} for f in m["files"]}
        for p in ("README.md", "release-manifest.json", *agent_docs.FILES):
            self.files[p] = {"type": "file", "path": p}
        self.manifest = (stage_dir / "release-manifest.json").read_bytes()
        if change:
            change(self)

    def tree(self, repo, revision):
        assert repo == "davehk/ndc-drug-crosswalk"
        return list(self.files.values())

    def download(self, repo, revision, path):
        assert path == "release-manifest.json"
        return self.manifest


def test_hf_check_passes_when_the_hub_matches(staged):
    assert huggingface.hub_problems(staged.out, FakeHub(staged.out)) == []


def test_hf_check_finds_a_changed_file_an_extra_parquet_and_a_stale_manifest(staged):
    def change(h):
        h.files["data/ndc_wide.parquet"]["lfs"]["oid"] = "0" * 64
        h.files["data/old.parquet"] = {"type": "file", "path": "data/old.parquet", "lfs": {"oid": "1" * 64}}
        h.manifest = b"{}"
        del h.files["llms.txt"]

    problems = huggingface.hub_problems(staged.out, FakeHub(staged.out, change))
    assert any(p.startswith("data/ndc_wide.parquet: Hub SHA-256 000") for p in problems)
    assert "data/old.parquet is on the Hub but not in the manifest" in problems
    assert "release-manifest.json on the Hub differs" in " ".join(problems)
    assert "llms.txt is missing" in problems


def test_cli_hf_stage(built, tmp_path, capsys):
    cli.main(["-q", "--data", str(built), "hf-stage", SNAP, "--out", str(tmp_path / "out"), "--tag", "v-test"])
    out = capsys.readouterr().out
    assert "staged 28 tables" in out and "tag v-test" in out
    assert "/resolve/v-test/" in (tmp_path / "out" / "llms.txt").read_text()
