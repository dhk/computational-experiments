"""The one-off dataset rename (bigquery/migrations/2026-12-06-rename-datasets.py), without Google Cloud."""

import importlib.util
from pathlib import Path

from fccasr import bigquery

HERE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "rename_datasets", HERE / "bigquery" / "migrations" / "2026-12-06-rename-datasets.py")
mig = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mig)


def test_names():
    assert bigquery.DATASETS == {"bronze": "fcc_wireless_bronze", "silver": "fcc_wireless_silver",
                                 "gold": "fcc_wireless"}
    assert bigquery.GOLD_DATASET == "fcc_wireless"
    assert set(bigquery.LEGACY_DATASETS) == set(bigquery.DATASETS)
    assert not set(bigquery.LEGACY_DATASETS.values()) & set(bigquery.DATASETS.values())


def test_split_and_copy_command():
    objs = [{"tableReference": {"tableId": "dim_owner"}, "type": "TABLE"},
            {"tableReference": {"tableId": "v_beam_wedge"}, "type": "VIEW"},
            {"tableReference": {"tableId": "uls_fact_microwave_path"}, "type": "TABLE"}]
    tables, views = mig.split_objects(objs)
    assert tables == ["dim_owner", "uls_fact_microwave_path"] and views == ["v_beam_wedge"]
    cmd = mig.copy_command("p", "fcc_asr", "fcc_wireless", "dim_owner")
    assert cmd[-3:] == ["-f", "p:fcc_asr.dim_owner", "p:fcc_wireless.dim_owner"] and "cp" in cmd


def test_compare():
    meta = {"numRows": "10", "type": "TABLE", "schema": {"fields": [{"name": "a", "description": "x"}]}}
    assert mig.compare(meta, dict(meta)) is None
    assert mig.compare(meta, None) == "missing in new dataset"
    assert "numRows" in mig.compare(meta, {**meta, "numRows": "9"})
    assert "described columns" in mig.compare(meta, {**meta, "schema": {"fields": [{"name": "a"}]}})


def test_views_recreated_in_new_dataset():
    cmds = mig.view_commands("p", "fcc_wireless", ["v_beam_wedge", "v_grid_cells", "v_microwave_path", "v_tower_map"])
    sql = " ".join(c[-1] for c in cmds)
    assert len(cmds) == 4 and "load" not in [w for c in cmds for w in c]
    for v in ("v_tower_map", "v_beam_wedge", "v_microwave_path", "v_grid_cells"):
        assert f"`p.fcc_wireless.{v}`" in sql
    assert "fcc_asr" not in sql
    assert mig.view_commands("p", "fcc_wireless", []) == []


def test_compare_flags_a_copied_expiration():
    meta = {"numRows": "10", "type": "TABLE", "schema": {"fields": []}}
    copied = {**meta, "timePartitioning": {"type": "DAY", "field": "snapshot_date", "expirationMs": "5184000000"}}
    assert "partitions after 60 days" in mig.compare(meta, copied)
    assert "table expiration set" in mig.compare(meta, {**meta, "expirationTime": "1800000000000"})
    assert mig.compare(meta, {**meta, "timePartitioning": {"type": "DAY", "field": "snapshot_date"}}) is None
