import json
import os
import subprocess
from datetime import date
from pathlib import Path

import pytest

from ndcx import dataroot, pipeline, sample, weekly
from ndcx.weekly import Target


@pytest.fixture
def world(tmp_path):
    """Two built sample snapshots (hand-placed, no URLs) and a folder of 'published' source files."""
    root = tmp_path / "data"
    sample.write_sample(root / "raw")
    pipeline.rebuild(root)
    for snap in sample.SNAPSHOTS:  # rebuild writes gold only for the last; every snapshot needs a report
        assert (root / "reports" / f"{snap.isoformat()}.json").exists()
    src = tmp_path / "src"
    src.mkdir()
    snap = sample.SNAPSHOTS[1]
    sample._zip(src / "ndctext.zip", sample.ndc_zip(snap))
    # FDA never posts an empty excluded file, and a file with no rows does not load
    sample._zip(src / "ndc_excluded.zip", sample.excluded_zip(sample.SNAPSHOTS[0]))
    (src / "nadac_2026.csv").write_text(sample.nadac(snap), newline="")
    sample._zip(src / "nsde.zip", {"Comprehensive NDC SPL Data Elements File.csv": sample.nsde()})
    targets = [
        Target("ndctext.zip", (src / "ndctext.zip").as_uri()),
        Target("ndc_excluded.zip", (src / "ndc_excluded.zip").as_uri()),
        Target("nsde.zip", (src / "nsde.zip").as_uri(), unzip_csv=True),
        Target("nadac_2026.csv", (src / "nadac_2026.csv").as_uri(), modified="2026-12-02"),
    ]
    return root, src, targets


def statuses(result):
    return {d.name: d.status for d in result["sources"]}


def test_first_run_downloads_builds_and_stops_before_bigquery(world):
    root, _, targets = world
    r = weekly.run(root, date(2026, 12, 6), targets=targets, via="python")
    assert r["status"] == "built-waiting-for-load", r["attention"]
    assert r["attention"] == []
    assert set(statuses(r).values()) == {"kept"}
    m = json.loads((root / "raw" / "2026-12-06" / "manifest.json").read_text())
    assert set(m["files"]) == {"ndctext.zip", "ndc_excluded.zip", "nsde_20261206.csv", "nadac_2026.csv"}
    nsde = m["files"]["nsde_20261206.csv"]
    assert nsde["member"] == "Comprehensive NDC SPL Data Elements File.csv" and nsde["zip_sha256"] != nsde["sha256"]
    assert m["files"]["nadac_2026.csv"]["catalogue_modified"] == "2026-12-02"
    assert (root / "reports" / "2026-12-06.json").exists()
    assert not (root / weekly.STAGING / "2026-12-06").exists()


def test_unchanged_sources_are_not_downloaded_and_make_no_snapshot(world):
    root, _, targets = world
    weekly.run(root, date(2026, 12, 6), targets=targets, via="python")
    r = weekly.run(root, date(2026, 12, 13), targets=targets, via="python")
    assert r["status"] == "nothing-new"
    assert set(statuses(r).values()) == {"unchanged"}
    assert not (root / "raw" / "2026-12-13").exists()


def test_only_the_changed_source_goes_into_the_new_snapshot(world):
    root, src, targets = world
    weekly.run(root, date(2026, 12, 6), targets=targets, via="python")
    (src / "nadac_2026.csv").write_text(sample.nadac(sample.SNAPSHOTS[0]), newline="")
    targets[3].modified = "2026-12-09"
    ts = (src / "ndctext.zip").stat().st_mtime + 86400  # new date, same bytes
    os.utime(src / "ndctext.zip", (ts, ts))
    r = weekly.run(root, date(2026, 12, 13), targets=targets, via="python")
    assert r["status"] == "built-waiting-for-load", r["attention"]
    s = statuses(r)
    assert s["nadac_2026.csv"] == "kept" and s["ndctext.zip"] == "same" and s["nsde.zip"] == "unchanged"
    assert r["kept"] == ["nadac_2026.csv"]


def test_dry_run_and_too_soon_download_nothing(world):
    root, _, targets = world
    r = weekly.run(root, date(2026, 12, 6), targets=targets, via="python", dry_run=True)
    assert r["status"] == "dry-run" and set(statuses(r).values()) == {"new"}
    assert not (root / "raw" / "2026-12-06").exists()
    weekly.run(root, date(2026, 12, 6), targets=targets, via="python")
    assert weekly.run(root, date(2026, 12, 9), targets=targets, via="python")["status"] == "too-soon"
    assert weekly.run(root, date(2026, 12, 6), targets=targets, via="python")["status"] == "already-built"


def test_an_unbuilt_or_half_made_snapshot_stops_the_run(world):
    root, _, targets = world
    (root / "raw" / "2026-12-20").mkdir()
    r = weekly.run(root, date(2026, 12, 20), targets=targets, via="python")
    assert r["status"] == "needs-a-look" and "without manifest.json" in r["attention"][0]
    (root / "raw" / "2026-12-20").rmdir()
    weekly.run(root, date(2026, 12, 6), targets=targets, via="python", build=False)
    r = weekly.run(root, date(2026, 12, 13), targets=targets, via="python")
    assert r["status"] == "needs-a-look" and "not built" in r["attention"][0]


def test_a_zip_without_exactly_one_csv_is_reported_not_kept(world):
    root, src, targets = world
    sample._zip(src / "nsde.zip", {"a.csv": "x", "b.csv": "y"})
    r = weekly.run(root, date(2026, 12, 6), targets=targets, via="python")
    assert statuses(r)["nsde.zip"] == "failed"
    assert any("nsde.zip" in a for a in r["attention"]) and r["status"] == "needs-a-look"


def test_compare_flags_shrinking_gold_new_surprises_and_new_reject_reasons():
    before = {"bronze": {"cms_sdud": {"rows": 1, "unexpected_columns": {"sdud.csv": ["Latitude"]}}},
              "rejects_by_reason": {"cpt_withheld": 60}, "gold_rows": {"ndc_wide": 1000, "fact_package_change": 0}}
    same = {"bronze": {"cms_sdud": {"rows": 1, "unexpected_columns": {"sdud.csv": ["Latitude"]}}},
            "rejects_by_reason": {"cpt_withheld": 900}, "gold_rows": {"ndc_wide": 950, "fact_package_change": 0}}
    assert weekly.compare(before, same) == []
    worse = {"bronze": {"cms_sdud": {"rows": 1, "missing_columns": {"sdud.csv": ["ndc"]}}, "cms_asp": "absent"},
             "rejects_by_reason": {"bad_date": 8014}, "gold_rows": {"ndc_wide": 800}}
    problems = weekly.compare(before, worse)
    assert len(problems) == 3
    assert any("missing_columns" in p for p in problems) and any("bad_date" in p for p in problems)
    assert any("ndc_wide: 1,000 rows before, 800 now" in p for p in problems)


def test_publish_loads_only_when_sync_has_nothing_to_do(tmp_path):
    calls = []

    def fake(answer_sync):
        def ndcx(data_root, *args, capture=False):
            calls.append(args)
            out = answer_sync if args[0] == "bq-sync" else ""
            return subprocess.CompletedProcess(args, 0, out, "")
        return ndcx

    assert weekly.publish(tmp_path, date(2026, 12, 6), fake("BigQuery matches the repo's definitions; nothing to do.\n")) == []
    assert [c[0] for c in calls] == ["bq-sync", "bq-load", "bq-check"] and calls[1][2] == "--execute"
    calls.clear()
    problems = weekly.publish(tmp_path, date(2026, 12, 6), fake("ndc.dim_labeler: add ['x']\n"))
    assert problems and "gate B" in problems[0] and [c[0] for c in calls] == ["bq-sync"]


def test_asp_reminder_names_the_quarter_that_is_due(tmp_path):
    raw = tmp_path / "raw"
    (raw / "2026-12-05").mkdir(parents=True)
    (raw / "2026-12-05" / "asp_payment_limit_2026q4.csv").write_text("")
    assert weekly.asp_reminder(raw, date(2026, 11, 20)) is None
    assert "2027q1" in weekly.asp_reminder(raw, date(2026, 12, 13))
    (raw / "2026-12-05" / "asp_payment_limit_2027q1.csv").write_text("")
    assert weekly.asp_reminder(raw, date(2026, 12, 13)) is None


def test_main_writes_the_last_result_and_exits_2_when_something_needs_a_look(tmp_path, monkeypatch):
    monkeypatch.setenv(dataroot.CONFIG_ENV, str(tmp_path / "shared-data.json"))
    root = tmp_path / "data"
    (root / "raw" / "2026-12-06").mkdir(parents=True)
    dataroot.mark(root, "shared", execute=True)
    assert weekly.main(["--data", str(root), "--snapshot-date", "2026-12-06"]) == 2
    last = json.loads((root / "logs" / "weekly-refresh.last.json").read_text())
    assert last["status"] == "needs-a-look" and last["exit"] == 2


def test_default_targets_cover_every_automatic_source():
    catalogue = [
        {"title": "NADAC (National Average Drug Acquisition Cost) 2026", "modified": "2026-12-09",
         "distribution": [{"downloadURL": "https://example.gov/nadac26.csv"}]},
        {"title": "State Drug Utilization Data 2025", "modified": "2026-11-20",
         "distribution": [{"downloadURL": "https://example.gov/sdud25.csv"}]},
        {"title": "Drug Products in the Medicaid Drug Rebate Program", "modified": "2026-10-01",
         "distribution": [{"downloadURL": "https://example.gov/mdrp.csv"}]},
    ]
    targets, attention = weekly.default_targets(catalogue=catalogue)
    by_name = {t.name: t for t in targets}
    assert attention == []
    assert {"ndctext.zip", "ndc_excluded.zip", "RxNorm_full_prescribe_current.zip", "nsde.zip",
            "nadac_2026.csv", "sdud_2025.csv", "mdrp_product.csv", "Core_MEDRT_XML.zip", "desc2026.zip",
            "supp2026.zip", "doid.obo", "mondo.obo"} == set(by_name)
    assert by_name["nadac_2026.csv"].modified == "2026-12-09" and by_name["nsde.zip"].unzip_csv
    assert Path(by_name["nsde.zip"].url).name == "Comprehensive_NDC_SPL_Data_Elements_File.zip"


def test_publish_runs_after_a_clean_build_only_when_asked(world):
    root, _, targets = world
    calls = []

    def ndcx(data_root, *args, capture=False):
        calls.append(args[0])
        out = "BigQuery matches the repo's definitions; nothing to do.\n" if args[0] == "bq-sync" else ""
        return subprocess.CompletedProcess(args, 0, out, "")

    r = weekly.run(root, date(2026, 12, 6), targets=targets, via="python", publish_after=True, ndcx=ndcx)
    assert r["status"] == "published" and calls == ["bq-sync", "bq-load", "bq-check"]


def test_main_refuses_a_folder_that_is_not_the_shared_one(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    with pytest.raises(SystemExit, match="no .ndcx-data-root.json"):
        weekly.main(["--data", str(root), "--dry-run"])
    dataroot.mark(root, "trial", execute=True)
    with pytest.raises(SystemExit, match="is a trial folder"):
        weekly.main(["--data", str(root), "--dry-run"])
