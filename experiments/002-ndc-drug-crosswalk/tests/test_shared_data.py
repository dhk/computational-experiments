"""One shared data folder, and builds and loads that refuse a source that should be there (2026-12-15).

MED-RT and MeSH were downloaded only into a trial worktree's own data folder. The shared build made
their tables empty, every check passed (0 rows locally, 0 in BigQuery), and the empty tables went public.
"""

import json
import shutil
from datetime import date

import pyarrow.parquet as pq
import pytest

from ndcx import acquire, bigquery, cli, dataroot, pipeline, sample

FIRST, SECOND = sample.SNAPSHOTS
# The sample's two snapshots both carry MED-RT; expect it from the first.
EXPECT_MEDRT = {"medrt": FIRST}


# -- the data folder ------------------------------------------------------------------------

def test_there_is_no_default_data_folder(monkeypatch):
    monkeypatch.delenv(dataroot.ENV, raising=False)
    with pytest.raises(SystemExit, match="no data folder"):
        cli.main(["rebuild"])


def test_the_environment_names_the_folder(tmp_path, monkeypatch):
    monkeypatch.setenv(dataroot.ENV, str(tmp_path))
    assert dataroot.resolve(None) == tmp_path.resolve()
    assert dataroot.resolve(tmp_path / "x") == (tmp_path / "x").resolve()  # --data wins


def test_unmarked_folder_is_refused_and_marking_prints_until_execute(tmp_path, capsys):
    with pytest.raises(SystemExit, match="no .ndcx-data-root.json"):
        cli.main(["--data", str(tmp_path), "build", "2026-11-22"])
    cli.main(["--data", str(tmp_path), "data-root", "shared"])
    assert "would write" in capsys.readouterr().out and dataroot.role(tmp_path) is None
    cli.main(["--data", str(tmp_path), "data-root", "shared", "--execute"])
    assert dataroot.role(tmp_path) == "shared"
    with pytest.raises(SystemExit, match="marked shared"):
        cli.main(["--data", str(tmp_path), "data-root", "trial", "--execute"])


def test_downloads_go_only_into_the_shared_folder_and_the_sample_only_into_a_trial(tmp_path):
    trial, shared = tmp_path / "trial", tmp_path / "shared"
    trial.mkdir()
    shared.mkdir()
    dataroot.mark(trial, "trial", execute=True)
    dataroot.mark(shared, "shared", execute=True)
    for cmd in (["acquire", "--source", "medrt"], ["register", "2026-12-14"], ["bq-load", "2026-12-14"],
                ["site-export"], ["bq-check", "2026-12-14"]):
        with pytest.raises(SystemExit, match="is a trial folder"):
            cli.main(["--data", str(trial), *cmd])
    with pytest.raises(SystemExit, match="is a shared folder"):
        cli.main(["--data", str(shared), "sample"])
    cli.main(["--data", str(trial), "sample"])
    assert (trial / "raw" / FIRST.isoformat() / "manifest.json").exists()


# -- acquire ---------------------------------------------------------------------------------

def test_acquire_picks_families_and_never_replaces_a_raw_file(tmp_path, monkeypatch):
    assert set(acquire.acquire_targets({"medrt"})) == {"Core_MEDRT_XML.zip"}
    with pytest.raises(ValueError, match="no download address"):
        acquire.acquire_targets({"cms_asp"})
    calls = []

    def fake_fetch(url, dest, via="auto"):
        calls.append(url)
        dest.write_bytes(b"x")
        return {"url": url, "sha256": "x", "bytes": 1}

    monkeypatch.setattr(acquire, "_fetch", fake_fetch)
    raw = tmp_path / "raw"
    acquire.acquire(raw, date(2026, 12, 14), acquire.acquire_targets({"medrt"}))
    with pytest.raises(FileExistsError, match="never replaced"):
        acquire.acquire(raw, date(2026, 12, 14), acquire.acquire_targets({"medrt", "mesh_desc"}))
    assert len(calls) == 1  # refused before downloading anything
    acquire.acquire(raw, date(2026, 12, 14), acquire.acquire_targets({"mesh_desc"}))
    assert set(acquire.read_manifest(raw / "2026-12-14")["files"]) == {"Core_MEDRT_XML.zip", "desc2026.zip"}


# -- builds ----------------------------------------------------------------------------------

def _sample_without(tmp_path, pattern: str):
    root = tmp_path / "data"
    sample.write_sample(root / "raw")
    for snap in sample.SNAPSHOTS:
        snap_dir = root / "raw" / snap.isoformat()
        for f in snap_dir.glob(pattern):
            f.unlink()
        m = acquire.read_manifest(snap_dir)
        m["files"] = {k: v for k, v in m["files"].items() if (snap_dir / k).exists()}
        (snap_dir / "manifest.json").write_text(json.dumps(m))
    return root


def test_rebuild_refuses_before_deleting_when_an_expected_source_has_no_raw_file(tmp_path):
    root = _sample_without(tmp_path, "Core_MEDRT*")
    (root / "gold").mkdir()
    (root / "gold" / "keep.parquet").write_bytes(b"kept")
    with pytest.raises(pipeline.MissingSourceError, match="(?s)nothing deleted.*medrt"):
        pipeline.rebuild(root, expected=EXPECT_MEDRT)
    assert (root / "gold" / "keep.parquet").exists()
    pipeline.rebuild(root, expected={"medrt": date(2027, 1, 1)})  # not expected yet: builds, empty


def test_build_refuses_gold_when_an_expected_source_was_never_loaded(tmp_path):
    root = _sample_without(tmp_path, "Core_MEDRT*")
    pipeline.build_snapshot(root, FIRST, gold=False, expected=EXPECT_MEDRT)
    with pytest.raises(pipeline.MissingSourceError, match="gold not built"):
        pipeline.build_snapshot(root, SECOND, expected=EXPECT_MEDRT)
    assert not (root / "reports" / f"{SECOND.isoformat()}.json").exists()  # weekly still sees it unbuilt


def test_a_source_loaded_in_an_earlier_snapshot_counts(tmp_path):
    root = tmp_path / "data"
    sample.write_sample(root / "raw")
    second = root / "raw" / SECOND.isoformat()
    for f in second.glob("Core_MEDRT*"):
        f.unlink()
    m = acquire.read_manifest(second)
    m["files"] = {k: v for k, v in m["files"].items() if (second / k).exists()}
    (second / "manifest.json").write_text(json.dumps(m))
    reports = pipeline.rebuild(root, expected=EXPECT_MEDRT)
    st = reports[-1]["sources"]["medrt"]
    assert st["state"] == "loaded" and st["last_loaded"]["medrt_association"] == FIRST.isoformat()


def test_report_lists_sources_and_gold_changes(built, tmp_path):
    root = tmp_path / "data"
    shutil.copytree(built, root)
    report = pipeline.build_snapshot(root, SECOND, expected={})
    assert report["sources"]["medrt"]["state"] == "loaded"
    assert report["gold_changes"] == {}  # same data as the last build of this snapshot
    s = pipeline.summary(report)
    assert s["sources"]["fda_ndc"] == "loaded" and s["gold_changes"] == {}


# -- loads -----------------------------------------------------------------------------------

def _no_query(*_):
    raise AssertionError("BigQuery should not be asked")


def test_load_finds_nothing_wrong_with_a_complete_build(built, monkeypatch):
    monkeypatch.setattr(pipeline, "EXPECTED_FROM", {"medrt": FIRST, "mesh_desc": FIRST, "fda_ndc": FIRST})
    assert bigquery.load_problems(built, SECOND, live=False, query=_no_query) == []


def test_load_refuses_to_replace_rows_with_an_empty_table(built, tmp_path):
    root = tmp_path / "data"
    shutil.copytree(built, root)
    path = root / "gold" / "bridge_ingredient_condition.parquet"
    pq.write_table(pq.read_table(path).slice(0, 0), path)
    name = "ndc.bridge_ingredient_condition"

    def live(_project, sql):
        assert "__TABLES__" in sql
        return [{"table_name": name, "row_count": "18132"}]

    problems = bigquery.load_problems(root, SECOND, query=live)
    assert len(problems) == 1 and "0 rows and would replace BigQuery's 18,132" in problems[0]
    assert bigquery.load_problems(root, SECOND, query=live, allow_empty=(name,)) == []
    assert bigquery.load_problems(root, SECOND, query=lambda *_: []) == []  # first load: nothing to lose


def test_load_and_check_name_a_missing_expected_source(built, tmp_path, monkeypatch):
    root = tmp_path / "data"
    shutil.copytree(built, root)
    shutil.rmtree(root / "bronze" / "medrt_association")
    monkeypatch.setattr(pipeline, "EXPECTED_FROM", {"medrt": FIRST})
    problems = bigquery.load_problems(root, SECOND, live=False, query=_no_query)
    assert len(problems) == 1 and problems[0].startswith("source: medrt is expected from")
    with pytest.raises(SystemExit, match="nothing loaded"):
        cli.main(["--data", str(root), "bq-load", SECOND.isoformat()])


def test_live_rows_query_reads_each_dataset():
    sql = bigquery.live_rows_query("p", ("silver", "gold"))
    assert "`p.ndc_silver.__TABLES__`" in sql and "`p.ndc.__TABLES__`" in sql and "UNION ALL" in sql


def test_only_a_missing_gold_file_is_a_local_problem(built, tmp_path):
    root = tmp_path / "data"
    shutil.copytree(built, root)
    path = root / "gold" / "dim_condition.parquet"
    pq.write_table(pq.read_table(path).slice(0, 0), path)
    assert bigquery.local_problems(root, SECOND) == []  # empty is caught against BigQuery, not here
    path.unlink()
    assert bigquery.local_problems(root, SECOND) == [
        "local build has no ndc.dim_condition: build 2026-11-29 first"]
