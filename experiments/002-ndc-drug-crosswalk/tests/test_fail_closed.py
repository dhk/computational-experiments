"""Checks that fail closed (PR 117 review, 2026-12-15).

A partition counts only when its file parsed; a rebuild replaces nothing until the whole staged
build has finished; a load reads only the files of the one finished build it names; an interrupted
download can be retried; and only one folder is the shared one, used by one command at a time.
"""

import json
import os
import shutil
import zipfile
from datetime import date

import pyarrow.parquet as pq
import pytest

from ndcx import acquire, bigquery, dataroot, pipeline, sample
from ndcx.bronze import LOADED, build_source, partition_loaded
from ndcx.sources import BY_TABLE

FIRST, SECOND = sample.SNAPSHOTS
SNAP = date(2026, 12, 14)
ASP = BY_TABLE["cms_asp_payment_limit"]
MEDRT = BY_TABLE["medrt_association"]


@pytest.fixture(autouse=True)
def own_config(tmp_path, monkeypatch):
    monkeypatch.setenv(dataroot.CONFIG_ENV, str(tmp_path / "config" / "shared-data.json"))


# -- a partition counts only when its file parsed --------------------------------------------

def _load(tmp_path, source, name, body):
    snap_dir = tmp_path / "raw"
    snap_dir.mkdir(exist_ok=True)
    for f in snap_dir.iterdir():
        f.unlink()
    if isinstance(body, dict):
        with zipfile.ZipFile(snap_dir / name, "w") as z:
            for member, text in body.items():
                z.writestr(member, text)
    else:
        (snap_dir / name).write_text(body)
    bronze = tmp_path / "bronze"
    stats = build_source(snap_dir, bronze, source, SNAP)
    return stats, bronze / source.table / SNAP.isoformat()


@pytest.mark.parametrize("name,body,why", [
    ("asp_payment_limit_2026q4.csv", "HCPCS Code,Short Description,Payment Limit\n", "no rows"),
    ("asp_payment_limit_2026q4.csv", "Title line\nfoo,bar\n1,2\n", "no header"),
    ("core_medrt_xml.zip", {"readme.txt": "not the XML"}, "no member"),
])
def test_a_file_that_does_not_parse_leaves_no_partition(tmp_path, name, body, why):
    source = MEDRT if name.endswith(".zip") else ASP
    good, part = _load(tmp_path, ASP, "asp_payment_limit_2026q4.csv",
                       "HCPCS Code,Short Description,Payment Limit\nJ0001,Thing,1.00\n")
    assert good["loaded"] and partition_loaded(part)["rows"] == 1
    stats, part = _load(tmp_path, source, name, body)
    assert why in stats["failed"] and not stats.get("loaded")
    assert not (part / "data.parquet").exists() and not (part / LOADED).exists()
    assert not (part / "data.parquet.part").exists()
    assert pipeline.last_loaded(tmp_path / "bronze", source.table, SNAP) is None


def test_a_file_from_before_the_record_does_not_count(tmp_path):
    part = tmp_path / "bronze" / ASP.table / SNAP.isoformat()
    part.mkdir(parents=True)
    (part / "data.parquet").write_bytes(b"made by an older build")
    assert pipeline.last_loaded(tmp_path / "bronze", ASP.table, SNAP) is None


def test_build_stops_when_a_present_file_does_not_load(tmp_path):
    root = tmp_path / "data"
    sample.write_sample(root / "raw")
    pipeline.rebuild(root, expected={})
    assert (root / "gold" / pipeline.BUILD_RECORD).exists()
    snap_dir = root / "raw" / SECOND.isoformat()
    (snap_dir / f"nadac_{SECOND.year}.csv").write_text("not,a,header\n")
    acquire.register_local(snap_dir, SECOND)
    with pytest.raises(pipeline.InvalidSourceError, match="cms_nadac: no header"):
        pipeline.build_snapshot(root, SECOND, expected={})
    assert not (root / "gold" / pipeline.BUILD_RECORD).exists()  # nothing can be loaded from this
    assert bigquery.local_problems(root, SECOND)[0].startswith("build: no finished build")


# -- a rebuild replaces nothing until the staged build has finished ----------------------------

@pytest.fixture
def rebuilt(tmp_path):
    root = tmp_path / "data"
    sample.write_sample(root / "raw")
    pipeline.rebuild(root, expected={})
    return root


def _snapshot_of_layers(root):
    return {str(f.relative_to(root)): f.read_bytes() for layer in ("gold", "reports")
            for f in sorted((root / layer).iterdir())}


def _drop(root, pattern):
    for snap_dir in (root / "raw").iterdir():
        for f in snap_dir.glob(pattern):
            f.unlink()
        m = acquire.read_manifest(snap_dir)
        m["files"] = {k: v for k, v in m["files"].items() if (snap_dir / k).exists()}
        (snap_dir / "manifest.json").write_text(json.dumps(m))


def test_rebuild_keeps_everything_when_only_one_asp_file_is_there(rebuilt):
    before = _snapshot_of_layers(rebuilt)
    _drop(rebuilt, "asp_ndc_hcpcs*")
    with pytest.raises(pipeline.MissingSourceError, match="(?s)nothing changed.*cms_asp_ndc_hcpcs"):
        pipeline.rebuild(rebuilt, expected={"cms_asp": FIRST})
    assert _snapshot_of_layers(rebuilt) == before
    assert not (rebuilt / pipeline.STAGING).exists()


def test_rebuild_keeps_everything_when_raw_has_no_manifests(rebuilt):
    before = _snapshot_of_layers(rebuilt)
    for m in (rebuilt / "raw").glob("*/manifest.json"):
        m.unlink()
    with pytest.raises(pipeline.MissingSourceError, match="no snapshot with a manifest.json"):
        pipeline.rebuild(rebuilt, expected={})
    assert _snapshot_of_layers(rebuilt) == before


def test_rebuild_keeps_everything_when_a_zip_lacks_its_member(rebuilt):
    before = _snapshot_of_layers(rebuilt)
    snap_dir = rebuilt / "raw" / SECOND.isoformat()
    with zipfile.ZipFile(snap_dir / "Core_MEDRT_XML.zip", "w") as z:
        z.writestr("readme.txt", "no XML")
    acquire.register_local(snap_dir, SECOND)
    with pytest.raises(pipeline.MissingSourceError, match="has no member matching"):
        pipeline.rebuild(rebuilt, expected={})
    assert _snapshot_of_layers(rebuilt) == before


def test_rebuild_keeps_everything_when_the_staged_build_fails(rebuilt):
    before = _snapshot_of_layers(rebuilt)
    snap_dir = rebuilt / "raw" / SECOND.isoformat()
    (snap_dir / f"nadac_{SECOND.year}.csv").write_text("not,a,header\n")  # found only by parsing
    acquire.register_local(snap_dir, SECOND)
    with pytest.raises(pipeline.InvalidSourceError):
        pipeline.rebuild(rebuilt, expected={})
    assert _snapshot_of_layers(rebuilt) == before
    assert not (rebuilt / pipeline.STAGING).exists() and not (rebuilt / pipeline.PREVIOUS).exists()
    assert bigquery.local_problems(rebuilt, SECOND) == []  # the old build can still be loaded


# -- a load reads only the files of the finished build it names --------------------------------

def test_load_refuses_another_snapshot_than_the_finished_build(rebuilt):
    problems = bigquery.local_problems(rebuilt, FIRST)
    assert problems[0].startswith(f"build: the finished build is for {SECOND}, not {FIRST}")


def test_load_refuses_files_changed_added_or_gone_since_the_build(rebuilt):
    gold = rebuilt / "gold" / "dim_condition.parquet"
    pq.write_table(pq.read_table(gold).slice(0, 0), gold)
    stray = rebuilt / "bronze" / "cms_sdud" / SECOND.isoformat()
    stray.mkdir(parents=True)
    (stray / "data.parquet").write_bytes(b"from somewhere else")
    problems = bigquery.local_problems(rebuilt, SECOND)
    assert "build: gold/dim_condition.parquet changed since the 2026-11-29 build" in problems
    assert f"build: bronze/cms_sdud/{SECOND}/data.parquet was not part of the 2026-11-29 build" in problems


def test_load_refuses_a_missing_history_of_an_expected_source(rebuilt, monkeypatch):
    (rebuilt / "silver" / "ndc_rxcui_history.parquet").unlink()
    pipeline.write_build_record(rebuilt, SECOND)
    monkeypatch.setattr(pipeline, "EXPECTED_FROM", {"rxnorm": FIRST})
    problems = bigquery.local_problems(rebuilt, SECOND)
    assert any(p.startswith("silver: ndc_silver.ndc_rxcui_history is missing") for p in problems)


# -- one shared folder, one command at a time --------------------------------------------------

def test_a_second_folder_cannot_be_marked_shared(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    dataroot.mark(a, "shared", execute=True)
    with pytest.raises(SystemExit, match="already the shared data folder"):
        dataroot.mark(b, "shared", execute=True)
    shutil.copy(a / dataroot.MARKER, b / dataroot.MARKER)  # a marker copied by hand
    with pytest.raises(SystemExit, match="is marked shared but is not the shared data folder"):
        dataroot.require(b, "bq-load", ("shared",))
    assert dataroot.require(a, "bq-load", ("shared",)) == "shared"


def test_a_second_command_on_the_same_folder_is_refused(tmp_path, monkeypatch):
    with dataroot.lock(tmp_path, "rebuild"):
        with pytest.raises(SystemExit, match="another ndcx command is using .*rebuild"):
            with dataroot.lock(tmp_path, "acquire"):
                pass
        monkeypatch.setattr(os, "getppid", os.getpid)  # as if started by the command holding it
        with dataroot.lock(tmp_path, "bq-load"):
            pass
    with dataroot.lock(tmp_path, "acquire"):  # free again once the first is done
        pass
