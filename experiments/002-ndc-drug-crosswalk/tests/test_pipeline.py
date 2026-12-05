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
