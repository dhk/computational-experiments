import json

import pyarrow.parquet as pq

from ndcx import pipeline, sample
from ndcx.bronze import build_bronze


def test_parallel_bronze_matches_sequential(tmp_path):
    raw = tmp_path / "raw"
    snap = sample.SNAPSHOTS[0]
    d = sample.write_sample(raw)[0]
    one = build_bronze(d, tmp_path / "b1", snap, workers=1)
    many = build_bronze(d, tmp_path / "b2", snap, workers=4)
    assert {t: s.get("rows") for t, s in one.items()} == {t: s.get("rows") for t, s in many.items()}
    for t, s in one.items():
        if s.get("present"):
            a = pq.read_table(tmp_path / "b1" / t / snap.isoformat() / "data.parquet")
            b = pq.read_table(tmp_path / "b2" / t / snap.isoformat() / "data.parquet")
            assert a.equals(b), t


def _summary(built, snap):
    return pipeline.summary(json.loads((built / "reports" / f"{snap.isoformat()}.json").read_text()))


def test_summary_lists_column_surprises(built):
    first, second = (_summary(built, d) for d in sample.SNAPSHOTS)
    assert first["bronze"]["fda_ndc_package"]["unexpected_columns"] == {"ndctext.zip:package.txt": ["FUTURE_FIELD"]}
    assert first["bronze"]["cms_sdud"]["rows"] == 4
    assert second["bronze"]["cms_sdud"] == "absent"
    assert second["gold_rows"]["ndc_wide"] > 0


def test_cms_asp_layout_reads_cleanly(built, q):
    s = _summary(built, sample.SNAPSHOTS[0])
    for table in ("cms_asp_payment_limit", "cms_asp_ndc_hcpcs"):
        assert "unexpected_columns" not in s["bronze"][table], s["bronze"][table]
        assert "missing_columns" not in s["bronze"][table], s["bronze"][table]
    assert s["bronze"]["cms_asp_payment_limit"]["rows"] == 3  # the row of bare commas is not a row
    assert q("select hcpcs_code, co_insurance_percentage::varchar from "
             "'$root/silver/asp_payment_limit/2026-11-22/data.parquet' order by 1") == [
        ("J9990", "20.000"), ("Q9990", "20.000")]
