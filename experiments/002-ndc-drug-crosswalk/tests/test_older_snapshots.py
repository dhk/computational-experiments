"""Reloading every snapshot's partitions from one rebuild (2026-12-24).

After the labeler-name fix (PR 139) the shared folder was rebuilt from raw, but ``bq-load`` could only
load the newest snapshot: older silver partitions in BigQuery kept names from the old build, and tables
added since (the ICD-10-CM ones) had no partitions there for the snapshots that carry them. A rebuild
now records every earlier snapshot's partitions, and ``bq-load --all-snapshots`` reloads them with the
same checks as the newest one.
"""

import json
import re
import shutil

import pyarrow.parquet as pq
import pytest

from ndcx import bigquery, cli, dataroot, pipeline, sample

FIRST, SECOND = sample.SNAPSHOTS
EXPECT = {"medrt": FIRST, "mesh_desc": FIRST, "fda_ndc": FIRST}


@pytest.fixture(autouse=True)
def own_config(tmp_path, monkeypatch):
    monkeypatch.setenv(dataroot.CONFIG_ENV, str(tmp_path / "config" / "shared-data.json"))
    monkeypatch.setattr(pipeline, "EXPECTED_FROM", EXPECT)


@pytest.fixture
def root(built, tmp_path):
    """A copy of the rebuilt sample that is this test's one shared folder."""
    out = tmp_path / "data"
    shutil.copytree(built, out)
    dataroot.mark(out, "shared", execute=True, out=lambda *_: None)
    return out


def _record(root):
    return json.loads((root / "gold" / pipeline.BUILD_RECORD).read_text())


def test_a_rebuild_records_every_earlier_snapshots_partitions(root):
    older = _record(root)["older_partitions"]
    assert older and all(k.split("/")[2] == FIRST.isoformat() for k in older)
    assert {k.split("/")[0] for k in older} == {"bronze", "silver"}
    assert bigquery.older_snapshots(root) == [FIRST]
    assert pipeline.older_partition_problems(root, FIRST) == []
    assert bigquery.older_load_problems(root, SECOND) == []


def test_a_single_build_vouches_only_for_its_own_snapshot(root):
    pipeline.write_build_record(root, SECOND)  # what build_snapshot writes
    assert "older_partitions" not in _record(root)
    assert bigquery.local_problems(root, SECOND) == []  # the newest snapshot still loads
    assert "single build" in pipeline.older_partition_problems(root, FIRST)[0]
    assert "run `ndcx rebuild` first" in bigquery.older_load_problems(root, SECOND)[0]


def test_older_partitions_changed_added_or_gone_are_refused(root):
    snap = FIRST.isoformat()
    changed = root / "silver" / "labeler" / snap / "data.parquet"
    pq.write_table(pq.read_table(changed).slice(0, 1), changed)
    gone = next(p for p in sorted((root / "bronze").glob(f"*/{snap}/data.parquet")))
    gone.unlink()
    stray = root / "silver" / "rejects_extra" / snap
    stray.mkdir(parents=True)
    (stray / "data.parquet").write_bytes(b"from somewhere else")
    problems = pipeline.older_partition_problems(root, FIRST)
    assert f"silver/labeler/{snap}/data.parquet changed since the {SECOND} rebuild" in problems
    assert f"{gone.relative_to(root)} is gone since the {SECOND} rebuild" in problems
    assert f"silver/rejects_extra/{snap}/data.parquet was not part of the {SECOND} rebuild" in problems
    # Loading bronze alone does not care about a silver partition.
    bronze_only = bigquery.older_load_problems(root, SECOND, ("bronze",))
    assert bronze_only == [f"build {FIRST}: {gone.relative_to(root)} is gone since the {SECOND} rebuild"]


def test_only_earlier_snapshots_load_with_a_build(root):
    assert "only earlier snapshots" in pipeline.older_partition_problems(root, SECOND)[0]


def test_partitions_only_loads_no_whole_table(root):
    cmds = bigquery.load_commands(root, FIRST, partitions_only=True)
    targets = [c[-2] for c in cmds]
    assert targets and all(t.endswith(f"${FIRST:%Y%m%d}") for t in targets)
    assert any(t.startswith("computational-experiments:ndc_silver.labeler$") for t in targets)
    assert not any(":ndc." in t or t.endswith("_history") for t in targets)


def test_bq_load_all_snapshots_prints_older_partitions_then_the_newest_build(root, capsys):
    cli.main(["--data", str(root), "bq-load", SECOND.isoformat(), "--all-snapshots"])
    lines = [l for l in capsys.readouterr().out.splitlines() if l.startswith("bq ")]
    older = [i for i, l in enumerate(lines) if f"${FIRST:%Y%m%d}" in l]
    newest = [i for i, l in enumerate(lines) if f"${SECOND:%Y%m%d}" in l or "ndc.dim_package " in l]
    assert older and newest and max(older) < min(newest)
    assert sum("ndc.dim_package " in l for l in lines) == 1  # whole tables load once
    cli.main(["--data", str(root), "bq-load", SECOND.isoformat()])
    assert f"${FIRST:%Y%m%d}" not in capsys.readouterr().out  # without the flag, as before


def test_bq_load_all_snapshots_refuses_after_a_single_build(root):
    pipeline.write_build_record(root, SECOND)
    with pytest.raises(SystemExit, match="nothing loaded"):
        cli.main(["--data", str(root), "bq-load", SECOND.isoformat(), "--all-snapshots"])


class Counts:
    """Answers count queries from the local build, with any counts the test overrides."""

    def __init__(self, root, override=None):
        self.root, self.override = root, override or {}

    def query(self, project, sql):
        snap = re.search(r"DATE '([0-9-]+)'", sql)
        from datetime import date
        d = date.fromisoformat(snap.group(1)) if snap else SECOND
        local = bigquery.local_counts(self.root, d, ("bronze", "silver"))
        names = re.findall(r"SELECT '([^']+)' AS table_name, COUNT\(\*\)", sql)
        return [{"table_name": n, "row_count": str(self.override.get((n, d), local[n]))} for n in names]


def test_earlier_partition_counts_match_or_are_named(root):
    lines = []
    assert bigquery.older_counts_problems(root, query=Counts(root).query, out=lines.append) == []
    assert re.match(r"earlier snapshots: (\d+) of \1 partitions match", lines[-1])
    bad = Counts(root, {("ndc_silver.labeler", FIRST): 1})
    problems = bigquery.older_counts_problems(root, query=bad.query, out=lambda *_: None)
    assert len(problems) == 1 and problems[0].startswith(f"row count ndc_silver.labeler at {FIRST}: local ")
