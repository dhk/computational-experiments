import hashlib
import json
import shutil
from datetime import date

import pytest

from ndcx import sample
from ndcx.acquire import acquire, register_local


@pytest.mark.parametrize("via", [
    "python",
    pytest.param("curl", marks=pytest.mark.skipif(not shutil.which("curl"), reason="curl not installed")),
])
def test_acquire_records_provenance(tmp_path, via):
    src = tmp_path / "src"
    src.mkdir()
    sample._zip(src / "ndctext.zip", sample.ndc_zip(sample.SNAPSHOTS[0]))
    snap_dir = acquire(tmp_path / "raw", snapshot_date=date(2026, 11, 22),
                       targets={"ndctext.zip": (src / "ndctext.zip").as_uri()}, via=via)
    m = json.loads((snap_dir / "manifest.json").read_text())
    f = m["files"]["ndctext.zip"]
    assert m["snapshot_date"] == "2026-11-22"
    assert f["sha256"] == hashlib.sha256((src / "ndctext.zip").read_bytes()).hexdigest()
    assert f["bytes"] == (src / "ndctext.zip").stat().st_size and f["url"].startswith("file:")


def test_register_keeps_downloads_and_reports_unrecognised_files(tmp_path):
    d = tmp_path / "raw" / "2026-11-22"
    d.mkdir(parents=True)
    (d / "nadac_2026.csv").write_text(sample.nadac(sample.SNAPSHOTS[0]))
    (d / "notes.txt").write_text("not a source")
    m = register_local(d, date(2026, 11, 22))
    assert set(m["files"]) == {"nadac_2026.csv", "notes.txt"}
    assert m["unrecognised"] == ["notes.txt"]
    assert m["files"]["nadac_2026.csv"]["url"] is None


def test_build_refuses_files_missing_from_the_manifest(tmp_path):
    from ndcx import pipeline
    root = tmp_path / "data"
    sample.write_sample(root / "raw")
    (root / "raw" / "2026-11-22" / "sdud_2024.csv").write_text(sample.sdud())
    with pytest.raises(ValueError, match="register"):
        pipeline.build_snapshot(root, date(2026, 11, 22))


def test_licensed_rxnorm_and_umls_files_are_refused(tmp_path):
    import zipfile
    from datetime import date

    import pytest

    from ndcx.acquire import register_local
    from ndcx.sources import LicensedSourceError, check_licence_free

    snap = tmp_path / "2026-12-06"
    snap.mkdir()
    ok = snap / "RxNorm_full_prescribe_12012026.zip"
    with zipfile.ZipFile(ok, "w") as z:
        z.writestr("rrf/RXNCONSO.RRF", "")
    check_licence_free(snap)

    full = snap / "RxNorm_full_12012026.zip"
    full.write_bytes(b"")
    with pytest.raises(LicensedSourceError, match="RxNorm_full_12012026.zip"):
        register_local(snap, date(2026, 12, 6))
    full.unlink()

    with zipfile.ZipFile(ok, "a") as z:
        z.writestr("META/MRCONSO.RRF", "")
    with pytest.raises(LicensedSourceError, match="MRCONSO"):
        check_licence_free(snap)


def test_medicaid_catalogue_picks_latest_year_csvs_and_canonical_names():
    from ndcx.acquire import medicaid_targets
    from ndcx.sources import BY_TABLE, find_files  # noqa: F401

    cat = [
        {"title": "NADAC (National Average Drug Acquisition Cost) 2025",
         "distribution": [{"downloadURL": "https://example.test/nadac-2025.csv", "mediaType": "text/csv"}]},
        {"title": "NADAC (National Average Drug Acquisition Cost) 2026",
         "distribution": [{"downloadURL": "https://example.test/nadac-2026.csv", "mediaType": "text/csv"}]},
        {"title": "State Drug Utilization Data 2024",
         "distribution": [{"downloadURL": "https://example.test/sdud-2024.csv"}]},
        {"title": "State Drug Utilization Data 2025",
         "distribution": [{"downloadURL": "https://example.test/sdud-2025.csv"}]},
        {"title": "Drug Products in the Medicaid Drug Rebate Program",
         "distribution": [{"downloadURL": "https://example.test/mdrp.csv", "format": "csv"}]},
        {"title": "NADAC Comparison 2027", "distribution": [{"downloadURL": "https://example.test/cmp.csv"}]},
        {"title": "NADAC (National Average Drug Acquisition Cost) 2027",
         "distribution": [{"downloadURL": "http://insecure.test/x.csv"}]},
    ]
    t = medicaid_targets(cat)
    assert t == {"nadac_2026.csv": "https://example.test/nadac-2026.csv",
                 "sdud_2025.csv": "https://example.test/sdud-2025.csv",
                 "mdrp_product.csv": "https://example.test/mdrp.csv"}
    assert medicaid_targets(cat, {"sdud": 2024})["sdud_2024.csv"] == "https://example.test/sdud-2024.csv"
    import fnmatch
    for name in t:  # every name lands on a source pattern the build reads
        assert any(fnmatch.fnmatch(name, s.pattern) for s in BY_TABLE.values()), name


def test_acquire_refuses_a_zip_that_is_not_a_zip(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "desc2027.zip").write_text("<html>bad url</html>")
    with pytest.raises(ValueError, match="did not return a zip file"):
        acquire(tmp_path / "raw", snapshot_date=date(2026, 11, 22),
                targets={"desc2027.zip": (src / "desc2027.zip").as_uri()}, via="python")
    snap = tmp_path / "raw" / "2026-11-22"
    assert not (snap / "desc2027.zip").exists() and not (snap / "desc2027.zip.part").exists()
