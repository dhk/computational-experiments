import io
import zipfile
from datetime import date

import pyarrow.parquet as pq

from fccasr.bronze import Suppressions, build_bronze, iter_records, split_record
from fccasr.sample import line


def _stats():
    return {"continuation_lines": 0, "orphan_lines": 0, "latin1_lines": 0}


def test_split_pads_short_and_keeps_extra_fields():
    assert split_record("RA|x", 4) == (["RA", "x", None, None], 2, None)
    assert split_record("RA|a|b|c|d|e", 4) == (["RA", "a", "b", "c"], 6, "d|e")


def test_embedded_line_breaks_are_joined_back():
    raw = [b"RE|1|first\r\n", b"continued\r\n", b"RE|2|second\r\n"]
    stats = _stats()
    assert list(iter_records(raw, "RE", stats)) == [(1, "RE|1|first\ncontinued"), (3, "RE|2|second")]
    assert stats["continuation_lines"] == 1


def test_orphan_lines_before_first_record_are_counted_not_kept():
    stats = _stats()
    assert list(iter_records([b"junk\n", b"HS|1\n"], "HS", stats)) == [(2, "HS|1")]
    assert stats["orphan_lines"] == 1


def test_non_utf8_falls_back_to_latin1():
    stats = _stats()
    [(n, text)] = iter_records(["EN|CAF\xc9".encode("latin-1")], "EN", stats)
    assert text == "EN|CAFÉ" and stats["latin1_lines"] == 1


def test_bronze_keeps_every_field_as_text(built):
    t = pq.read_table(built / "bronze" / "reg_ra" / "2026-11-22" / "data.parquet")
    assert t.num_rows == 3
    assert t.schema.field("unique_system_identifier").type == "string"
    assert t.column("date_issued").to_pylist()[1] == "02/30/2020"  # bad value preserved
    assert set(t.column("_source_sha256").to_pylist()) != {None}


def test_suppression_removes_rows(tmp_path):
    snap = date(2026, 1, 4)
    d = tmp_path / "raw"
    d.mkdir()
    buf = io.StringIO()
    for usi, reg in ((1, "1000001"), (2, "1000002")):
        buf.write(line("HS", registration_number=reg, unique_system_identifier=usi, description="x") + "\r\n")
    with zipfile.ZipFile(d / "r_tower.zip", "w") as zf:
        zf.writestr("HS.dat", buf.getvalue())
    sup = tmp_path / "suppressions.csv"
    sup.write_text("key,value\nregistration_number,1000002\n")
    report = build_bronze(d, tmp_path / "bronze", snap, suppressions=Suppressions.load(sup))
    assert report["reg_hs"]["rows"] == 1 and report["reg_hs"]["suppressed"] == 1
    assert report["reg_ra"] == {"missing": True}


def test_rebuild_without_raw_snapshots_refuses_and_deletes_nothing(tmp_path):
    import pytest

    from fccasr import pipeline as asr_pipeline
    from fccasr.uls import pipeline as uls_pipeline

    for module, root in ((asr_pipeline, tmp_path), (uls_pipeline, tmp_path / "uls")):
        built = root / "gold" / "kept.parquet"
        built.parent.mkdir(parents=True)
        built.write_bytes(b"built earlier")
        with pytest.raises(SystemExit, match="Nothing was deleted"):
            module.rebuild(tmp_path)
        assert built.read_bytes() == b"built earlier"
