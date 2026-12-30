import csv
import json

import duckdb

from fccasr import memtrace


def _rows(path):
    with open(path) as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def test_steps_record_memory_and_summary(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(memtrace.TRACE_ENV, raising=False)
    con = duckdb.connect()
    con.execute(f"set temp_directory = '{tmp_path / 'spill'}'")
    trace = tmp_path / "reports" / "2026-12-13.memory.tsv"
    with memtrace.run(trace, "abc1234") as summary:
        with memtrace.step("bronze"):
            with memtrace.step("micro:uls_fr", con, tmp_path / "spill"):
                con.sql("create table t as select range as i from range(100000)")
        with memtrace.step("silver"):
            pass
    steps = _rows(tmp_path / "reports" / "2026-12-13.memory-steps.tsv")
    assert [r["step"] for r in steps] == ["total/bronze/micro:uls_fr", "total/bronze", "total/silver", "total"]
    inner = steps[0]
    assert inner["duckdb_mem_mb"] != "" and inner["duckdb_limit"] != ""
    assert float(inner["rss_peak_mb"]) >= max(float(inner["rss_start_mb"]), float(inner["rss_end_mb"])) > 0
    assert set(summary["peak_rss_mb_by_step"]) == {"bronze", "silver"}
    assert {r["build_commit"] for r in steps} == {"abc1234"} and summary["build_commit"] == "abc1234"
    assert summary["peak_rss_mb"] >= max(summary["peak_rss_mb_by_step"].values())
    assert _rows(trace)[0].keys() == {"seconds", "rss_mb", "step"}
    assert "memory: bronze peak" in capsys.readouterr().err


def test_steps_outside_a_run_and_tracing_off_do_nothing(tmp_path, monkeypatch):
    with memtrace.step("loose"):  # no run: a no-op
        pass
    monkeypatch.setenv(memtrace.TRACE_ENV, "off")
    with memtrace.run(tmp_path / "x.memory.tsv") as summary, memtrace.step("bronze"):
        pass
    assert summary == {} and not list(tmp_path.iterdir())


def test_trace_path_can_be_redirected(tmp_path, monkeypatch):
    monkeypatch.setenv(memtrace.TRACE_ENV, str(tmp_path / "elsewhere.tsv"))
    with memtrace.run(tmp_path / "default.memory.tsv") as summary:
        pass
    assert (tmp_path / "elsewhere.tsv").exists() and (tmp_path / "elsewhere-steps.tsv").exists()
    assert not (tmp_path / "default.memory.tsv").exists()
    assert summary["trace"] == str(tmp_path / "elsewhere.tsv")


def test_memory_limit_override(monkeypatch):
    con = duckdb.connect()
    before = con.execute("select current_setting('memory_limit')").fetchone()[0]
    monkeypatch.delenv(memtrace.LIMIT_ENV, raising=False)
    memtrace.apply_limit(con)
    assert con.execute("select current_setting('memory_limit')").fetchone()[0] == before
    monkeypatch.setenv(memtrace.LIMIT_ENV, "1GB")
    memtrace.apply_limit(con)
    assert con.execute("select current_setting('memory_limit')").fetchone()[0] in ("953.6 MiB", "1.0 GiB", "1000.0 MB")


def test_every_build_writes_its_memory_trace(built):
    reports = sorted((built / "reports").glob("*.json"))
    assert reports
    for report in reports:
        date = report.stem
        memory = json.loads(report.read_text())["memory"]
        assert set(memory["peak_rss_mb_by_step"]) >= {"asr-bronze", "asr-silver"}
        assert (built / "reports" / f"{date}.memory.tsv").exists()
        assert (built / "reports" / f"{date}.memory-steps.tsv").exists()


def test_rss_fallback_units(monkeypatch):
    """Without /proc, ru_maxrss is bytes on macOS and KiB elsewhere."""
    import builtins
    import resource
    import sys

    def no_proc(path, *a, **k):
        raise OSError("no /proc")

    monkeypatch.setattr(builtins, "open", no_proc)
    monkeypatch.setattr(resource, "getrusage", lambda who: type("R", (), {"ru_maxrss": 512 * 2**20})())
    monkeypatch.setattr(sys, "platform", "darwin")
    assert memtrace._rss_mb() == 512
    monkeypatch.setattr(sys, "platform", "linux")
    assert memtrace._rss_mb() == 512 * 1024


def test_spill_size_counts_only_duckdb_temp_files(tmp_path):
    (tmp_path / "micro.parquet").write_bytes(b"x" * 2**20)  # a finished output beside the spill
    assert memtrace._dir_mb(tmp_path) == 0
    (tmp_path / "duckdb_temp_storage_S8K-0.tmp").write_bytes(b"x" * 2**20)
    assert memtrace._dir_mb(tmp_path) == 1


def test_history_merges_honour_the_limit_override(monkeypatch):
    import pyarrow as pa

    from fccasr import scd2
    seen = []
    real = memtrace.apply_limit
    monkeypatch.setattr(memtrace, "apply_limit", lambda con: (seen.append(1), real(con)))
    monkeypatch.setenv(memtrace.LIMIT_ENV, "1GB")
    spec = scd2.SCD2Spec(name="o", key=("k",), tracked=("v",))
    scd2.merge(spec, None, pa.table({"k": ["a"], "v": ["x"]}), __import__("datetime").date(2026, 1, 4))
    assert seen
