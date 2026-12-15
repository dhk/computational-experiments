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


@pytest.fixture(autouse=True)
def own_config(tmp_path, monkeypatch):
    """Each test names its own shared folder, apart from the session's ``built`` one."""
    monkeypatch.setenv(dataroot.CONFIG_ENV, str(tmp_path / "config" / "shared-data.json"))


def _shared_copy(built, tmp_path):
    """A copy of the built sample that is this test's one shared folder."""
    root = tmp_path / "data"
    shutil.copytree(built, root)
    dataroot.mark(root, "shared", execute=True, out=lambda *_: None)  # keeps the copied id, writes the config
    return root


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

def _fake_fetch(calls, fail=()):
    def fetch(url, dest, via="auto", finish=True):
        calls.append(url)
        if url in fail:
            dest.with_name(dest.name + ".part").write_bytes(b"half")
            raise OSError(f"curl failed for {url}")
        part = dest.with_name(dest.name + ".part")
        part.write_bytes(url.encode())
        info = {"url": url, "sha256": acquire.sha256_file(part), "bytes": part.stat().st_size}
        if finish:
            part.replace(dest)
        return info
    return fetch


def test_acquire_picks_families_and_never_replaces_a_raw_file(tmp_path, monkeypatch):
    assert set(acquire.acquire_targets({"medrt"})) == {"Core_MEDRT_XML.zip"}
    with pytest.raises(ValueError, match="no download address"):
        acquire.acquire_targets({"cms_asp"})
    calls = []
    monkeypatch.setattr(acquire, "_fetch", _fake_fetch(calls))
    raw = tmp_path / "raw"
    snap_dir = raw / "2026-12-14"
    snap_dir.mkdir(parents=True)
    (snap_dir / "desc2026.zip").write_bytes(b"placed by hand")  # not a recorded download
    with pytest.raises(FileExistsError, match="never replaced"):
        acquire.acquire(raw, date(2026, 12, 14), acquire.acquire_targets({"medrt", "mesh_desc"}))
    assert calls == []  # refused before downloading anything
    (snap_dir / "desc2026.zip").unlink()
    acquire.acquire(raw, date(2026, 12, 14), acquire.acquire_targets({"medrt"}))
    acquire.acquire(raw, date(2026, 12, 14), acquire.acquire_targets({"medrt", "mesh_desc"}))
    assert len(calls) == 2  # MED-RT was not fetched again
    assert set(acquire.read_manifest(snap_dir)["files"]) == {"Core_MEDRT_XML.zip", "desc2026.zip"}
    (snap_dir / "Core_MEDRT_XML.zip").write_bytes(b"changed")
    with pytest.raises(FileExistsError, match="no longer matches"):
        acquire.acquire(raw, date(2026, 12, 14), acquire.acquire_targets({"medrt"}))


def test_acquire_retried_after_a_failed_download_fetches_only_the_rest(tmp_path, monkeypatch):
    targets = acquire.acquire_targets({"medrt", "mesh_desc", "mesh_supp"})
    desc = targets["desc2026.zip"]
    calls = []
    monkeypatch.setattr(acquire, "_fetch", _fake_fetch(calls, fail={desc}))
    raw = tmp_path / "raw"
    snap_dir = raw / "2026-12-14"
    with pytest.raises(OSError, match="curl failed"):
        acquire.acquire(raw, date(2026, 12, 14), targets)
    assert set(acquire.read_manifest(snap_dir)["files"]) == {"Core_MEDRT_XML.zip"}  # recorded as it finished
    assert not list(snap_dir.glob("*.part"))
    calls.clear()
    monkeypatch.setattr(acquire, "_fetch", _fake_fetch(calls))
    acquire.acquire(raw, date(2026, 12, 14), targets)  # the same command again
    assert sorted(calls) == sorted(u for n, u in targets.items() if n != "Core_MEDRT_XML.zip")
    m = acquire.read_manifest(snap_dir)["files"]
    assert set(m) == set(targets) and m["Core_MEDRT_XML.zip"]["url"] == targets["Core_MEDRT_XML.zip"]


def test_acquire_finishes_a_move_a_crash_interrupted(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(acquire, "_fetch", _fake_fetch(calls))
    raw = tmp_path / "raw"
    snap_dir = raw / "2026-12-14"
    targets = acquire.acquire_targets({"medrt"})
    acquire.acquire(raw, date(2026, 12, 14), targets)
    (snap_dir / "Core_MEDRT_XML.zip").replace(snap_dir / "Core_MEDRT_XML.zip.part")  # recorded, not yet renamed
    acquire.acquire(raw, date(2026, 12, 14), targets)
    assert len(calls) == 1 and (snap_dir / "Core_MEDRT_XML.zip").exists()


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
    with pytest.raises(pipeline.MissingSourceError, match="(?s)nothing changed.*medrt"):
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
    pipeline.write_build_record(root, SECOND)  # as if the build itself had made it empty
    name = "ndc.bridge_ingredient_condition"

    def live(_project, sql):
        assert "__TABLES__" in sql
        return [{"table_name": name, "row_count": "18132"}]

    problems = bigquery.load_problems(root, SECOND, query=live)
    assert len(problems) == 1 and "0 rows and would replace BigQuery's 18,132" in problems[0]
    assert bigquery.load_problems(root, SECOND, query=live, allow_empty=(name,)) == []
    assert bigquery.load_problems(root, SECOND, query=lambda *_: []) == []  # first load: nothing to lose


def test_load_and_check_name_a_missing_expected_source(built, tmp_path, monkeypatch):
    root = _shared_copy(built, tmp_path)
    shutil.rmtree(root / "bronze" / "medrt_association")
    pipeline.write_build_record(root, SECOND)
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
    pipeline.write_build_record(root, SECOND)
    assert bigquery.local_problems(root, SECOND) == []  # empty is caught against BigQuery, not here
    path.unlink()
    assert bigquery.local_problems(root, SECOND) == [
        "build: gold/dim_condition.parquet is gone since the 2026-11-29 build"]
    pipeline.write_build_record(root, SECOND)  # a build that did not make it
    assert bigquery.local_problems(root, SECOND) == [
        "local build has no ndc.dim_condition: build 2026-11-29 first"]
