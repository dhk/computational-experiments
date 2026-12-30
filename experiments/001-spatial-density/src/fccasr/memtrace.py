"""Memory tracing for builds: where a run's memory goes, step by step.

Every ``build`` and ``uls-build`` snapshot writes, beside its report in
``<data>/reports`` or ``<data>/uls/reports``:

* ``<date>.memory.tsv``: one row every 0.25 s with the process's resident
  memory (``VmRSS`` from ``/proc/self/status``) and the step it is in;
* ``<date>.memory-steps.tsv``: one row per step as it ends, with its duration,
  the process's memory at start and end and its peak inside the step, and, where
  the step names its DuckDB connection, what DuckDB says it holds
  (``duckdb_memory()``: in memory and spilled to temp files), that connection's
  ``memory_limit`` and the size of its spill files (``duckdb_temp*``).

The build's report JSON gets ``memory``: the peak, and the peak of each
top-level step, and the same lines go to stderr so they land in the build log.

Resident memory counts everything in the process: DuckDB's buffer pool (which
keeps pages up to ``memory_limit`` even when it no longer needs them), Arrow
and Python objects outside DuckDB, and memory-mapped file pages. Comparing it
with DuckDB's own numbers shows which of these a peak is.

Sampling reads one small file four times a second on a background thread, so
it costs nothing measurable. ``FCCASR_MEMTRACE=off`` turns it off;
``FCCASR_MEMTRACE=<path.tsv>`` writes the samples there instead.
``FCCASR_DUCKDB_MEMORY_LIMIT`` (for example ``2GB``) sets ``memory_limit`` on
every DuckDB connection the builds open; unset, every connection keeps the
limit it has today.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import duckdb

TRACE_ENV = "FCCASR_MEMTRACE"
LIMIT_ENV = "FCCASR_DUCKDB_MEMORY_LIMIT"
INTERVAL = 0.25


def limit_override() -> str | None:
    return os.environ.get(LIMIT_ENV) or None


def apply_limit(con) -> None:
    """Set ``memory_limit`` from ``FCCASR_DUCKDB_MEMORY_LIMIT`` when it is set; otherwise leave it."""
    limit = limit_override()
    if limit:
        con.execute(f"set memory_limit = '{limit}'")


def _rss_mb() -> float:
    try:
        with open("/proc/self/status") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except OSError:
        pass
    try:  # not Linux: peak so far, the best there is; macOS reports bytes, others KiB
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak / 2**20 if sys.platform == "darwin" else peak / 1024
    except (ImportError, AttributeError):
        return 0.0


def _dir_mb(path: Path | None) -> float | None:
    """Size of DuckDB's own spill files in ``path`` (``duckdb_temp*``), not anything else kept there."""
    if path is None or not Path(path).exists():
        return None
    return sum(f.stat().st_size for f in Path(path).glob("duckdb_temp*") if f.is_file()) / 2**20


class _Tracer:
    def __init__(self, path: Path, commit: str | None = None):
        self.path = Path(path)
        self.commit = commit or ""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.steps_path = self.path.with_name(self.path.name.removesuffix(".tsv") + "-steps.tsv")
        self.top: dict[str, float] = {}  # peak RSS of each step directly under "total"
        self.top_total = 0.0
        self.t0 = time.monotonic()
        self.stack: list[str] = []
        self.peaks: list[float] = []  # peak RSS of each open step
        self.lock = threading.Lock()
        self.samples = open(self.path, "w", buffering=1)  # noqa: SIM115 - open for the whole build
        self.samples.write("seconds\trss_mb\tstep\n")
        self.steps = open(self.steps_path, "w", buffering=1)  # noqa: SIM115 - open for the whole build
        self.steps.write("step\tstart_s\tseconds\trss_start_mb\trss_peak_mb\trss_end_mb\t"
                         "duckdb_mem_mb\tduckdb_spill_mb\tduckdb_limit\tspill_files_mb\tbuild_commit\n")
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.stop.set()
        self.thread.join()
        self.samples.close()
        self.steps.close()

    def summary(self) -> dict:
        return {"peak_rss_mb": round(self.top_total),
                "peak_rss_mb_by_step": {k: round(v) for k, v in self.top.items()},
                "trace": str(self.path), "steps": str(self.steps_path), "build_commit": self.commit or None}

    def _sample(self) -> float:
        rss = _rss_mb()
        with self.lock:
            self.peaks = [max(p, rss) for p in self.peaks]
            step = "/".join(self.stack) or "-"
        self.samples.write(f"{time.monotonic() - self.t0:.2f}\t{rss:.0f}\t{step}\n")
        return rss

    def _run(self) -> None:
        while not self.stop.wait(INTERVAL):
            self._sample()

    @contextmanager
    def step(self, name: str, con=None, temp_dir: Path | None = None):
        rss0 = self._sample()
        start = time.monotonic() - self.t0
        with self.lock:
            self.stack.append(name)
            self.peaks.append(rss0)
            label = "/".join(self.stack)
        try:
            yield
        finally:
            rss1 = self._sample()
            with self.lock:
                peak = max(self.peaks.pop(), rss1)
                self.stack.pop()
            mem = spill = limit = None
            if con is not None:
                try:
                    mem, spill = con.execute("select sum(memory_usage_bytes) / 2^20, "
                                             "sum(temporary_storage_bytes) / 2^20 from duckdb_memory()").fetchone()
                    limit = con.execute("select current_setting('memory_limit')").fetchone()[0]
                except duckdb.Error:  # a closed connection or an older DuckDB: leave the columns empty
                    mem = spill = limit = None
            if label.count("/") == 1:
                self.top[label.split("/", 1)[1]] = max(self.top.get(label.split("/", 1)[1], 0.0), peak)
            elif label == "total":
                self.top_total = peak
            tmp = _dir_mb(temp_dir)
            fmt = lambda v: "" if v is None else (f"{v:.0f}" if isinstance(v, float) else str(v))
            self.steps.write("\t".join([label, f"{start:.1f}", f"{time.monotonic() - self.t0 - start:.1f}",
                                        f"{rss0:.0f}", f"{peak:.0f}", f"{rss1:.0f}", fmt(mem), fmt(spill),
                                        fmt(limit), fmt(tmp), self.commit]) + "\n")


_active: _Tracer | None = None


@contextmanager
def run(path: Path, commit: str | None = None):
    """Trace one build into ``path`` (and ``*-steps.tsv`` beside it).

    ``commit`` (the code the build runs from) goes on every step row, so a trace says what built it.
    Yields a dict that holds the summary once the build ends; it stays empty when
    tracing is off or another build in the same process is already being traced.
    """
    global _active
    summary: dict = {}
    setting = os.environ.get(TRACE_ENV, "")
    if setting.lower() in ("off", "0", "false", "no") or _active is not None:  # off, or inside another trace
        yield summary
        return
    tracer = _Tracer(Path(setting) if setting else Path(path), commit)
    _active = tracer
    try:
        with tracer.step("total"):
            yield summary
    finally:
        _active = None
        tracer.close()
        summary.update(tracer.summary())
        for name, mb in summary.get("peak_rss_mb_by_step", {}).items():
            print(f"memory: {name} peak {mb:,.0f} MB", file=sys.stderr)


@contextmanager
def step(name: str, con=None, temp_dir: Path | None = None):
    """Mark a step of a build. With ``con``, also record what that DuckDB connection holds at its end."""
    tracer = _active
    if tracer is None:
        yield
        return
    with tracer.step(name, con, temp_dir):
        yield
