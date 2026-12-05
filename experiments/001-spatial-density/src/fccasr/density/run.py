"""Build every layout on the corpus, replay an update stream, score all methods, write results.

``fccasr density`` calls ``run``. Results go to ``results/<snapshot>/`` as
``grid-overlays.json`` (everything measured) and ``grid-overlays.md`` (the
summary tables).
"""

from __future__ import annotations

import json
import os
import platform
import random
import statistics
import time
import tracemalloc
from collections import Counter
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path

import numpy as np

from . import clusters, evaluate, export, h3cells, windows
from . import corpus as corpus_mod

TOPK = (10, 100, 1000)


def _versions() -> dict:
    out = {"python": platform.python_version()}
    for pkg in ("numpy", "scipy", "scikit-learn", "h3", "pyproj", "duckdb"):
        try:
            out[pkg] = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            out[pkg] = None
    return out


def _environment() -> dict:
    return {"platform": platform.platform(), "machine": platform.machine(),
            "processor": platform.processor() or None, "cpus": os.cpu_count(),
            "note": "Timings are a smoke run on this machine, not the controlled benchmark the "
                    "specification calls for."}


def _timed(fn, reps: int = 3):
    times, out = [], None
    for _ in range(reps):
        t0 = time.perf_counter()
        out = fn()
        times.append(time.perf_counter() - t0)
    return out, times


def _peak_bytes(fn) -> int:
    tracemalloc.start()
    try:
        fn()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def _layout_widths(layout) -> list[float]:
    """The window widths a layout is a comparator for."""
    if isinstance(layout, windows.SquareLayout):
        return [layout.width]
    out = []
    for w in windows.SCALES_MI:
        a = w * w
        if layout.disk and layout.res == h3cells.nearest_resolution(a, h3cells.DISK_CELLS) or not layout.disk and (layout.res == h3cells.nearest_resolution(a) or layout.res in h3cells.bracket(a)):
            out.append(w)
    return out


def _centers(layout, keys: list[int]) -> tuple[np.ndarray, np.ndarray]:
    """Candidate centres on the plane, where the common objective scores them."""
    if isinstance(layout, windows.SquareLayout) and layout.frame == "plane":
        c = np.array([layout.center(k) for k in keys]) if keys else np.zeros((0, 2))
        return c[:, 0], c[:, 1]
    if isinstance(layout, windows.SquareLayout):
        return corpus_mod.project(*layout.centers_latlng(keys))
    ll = np.array([layout.center_latlng(k) for k in keys]) if keys else np.zeros((0, 2))
    return corpus_mod.project(ll[:, 0], ll[:, 1])


def build_layouts(c, layouts) -> tuple[list[dict], dict]:
    rows, counts_by = [], {}
    for lay in layouts:
        args = (c.x, c.y, c.lat, c.lon)
        counts, times = _timed(lambda lay=lay, args=args: windows.full_counts(lay, *args))
        peak = _peak_bytes(lambda lay=lay, args=args: windows.full_counts(lay, *args))
        vals = np.fromiter(counts.values(), dtype=np.int64)
        _, top_times = _timed(lambda counts=counts: [windows.top(counts, n) for n in TOPK], reps=3)
        row = {"layout": lay.name, "kind": type(lay).__name__, "for_widths_mi": _layout_widths(lay),
               "nominal_area_mi2": lay.area, "memberships_per_point": len(lay.point_keys(
                   float(c.x[0]), float(c.y[0]), float(c.lat[0]), float(c.lon[0]))),
               "occupied": len(counts), "count_max": int(vals.max()), "count_p50": float(np.median(vals)),
               "count_p99": float(np.percentile(vals, 99)), "singletons": int((vals == 1).sum()),
               "full_count_seconds": times, "full_count_peak_bytes": peak,
               "top_10_100_1000_seconds": top_times}
        if isinstance(lay, h3cells.H3Layout):
            # real areas of the occupied cells (or disks), which vary over the sphere
            keys = list(counts)
            areas = np.array([lay.actual_area_mi2(k) for k in keys])
            row["actual_area_mi2"] = {"min": float(areas.min()), "p50": float(np.median(areas)),
                                      "max": float(areas.max())}
        rows.append(row)
        counts_by[lay.name] = counts
    return rows, counts_by


def top_windows(c, counts_by, n: int = 10, frame: str = "geo") -> dict:
    """The densest overlapping windows at each scale, located, for reading the results."""
    out = {}
    states = np.array(c.state)
    for w in windows.SCALES_MI:
        lay = windows.SquareLayout(w, True, frame)
        rows = []
        for key, cnt in windows.top(counts_by[lay.name], n):
            if frame == "plane":
                x0, y0, x1, y1 = lay.bounds(key)
                m = (c.x >= x0) & (c.x < x1) & (c.y >= y0) & (c.y < y1)
                cx, cy = lay.center(key)
                lat, lon = (float(v[0]) for v in corpus_mod.unproject([cx], [cy]))
                where = {"bounds_mi": [x0, y0, x1, y1]}
            else:
                m = lay.contains(key, c.lat, c.lon)
                lat, lon = lay.center_latlng(key)
                where = {"bounds_deg": [round(v, 5) for v in lay.bounds_latlng(key)]}  # S, W, N, E
            st = Counter(states[m].tolist()).most_common(2)
            rows.append({"count": cnt, "center_lat": round(lat, 4), "center_lon": round(lon, 4),
                         "states": [s for s, _ in st], **where})
        out[f"{w:g}"] = rows
    return out


def update_stream(c, n_ops: int, seed: int) -> list[tuple]:
    """A deterministic simulated update stream (there is one FCC snapshot, so no observed changes yet).

    Mix: 30% inserts near an existing structure, 30% deletes, 40% relocations,
    half of them short moves (under 5 miles) and half to anywhere in the corpus.
    Coordinates on exact stride boundaries are mixed in to exercise the
    half-open rule.
    """
    rng = random.Random(seed)
    present = list(c.ids)
    pos = {pid: i for i, pid in enumerate(present)}
    ops, n_new = [], 0
    xs, ys = [], []
    for _ in range(n_ops):
        r = rng.random()
        if r < 0.3:
            j = rng.randrange(len(c.ids))
            x, y = c.x[j] + rng.gauss(0, 2), c.y[j] + rng.gauss(0, 2)
            if rng.random() < 0.05:
                x = round(x / 1.5) * 1.5  # on a 3-mile-scale stride line, and so on every scale's
            pid = f"SIM{n_new:07d}"
            n_new += 1
            ops.append(["insert", pid, x, y])
            pos[pid] = len(present)
            present.append(pid)
        elif r < 0.6:
            k = rng.randrange(len(present))
            pid = present[k]
            present[k] = present[-1]
            pos[present[k]] = k
            present.pop()
            del pos[pid]
            ops.append(["delete", pid])
        else:
            pid = present[rng.randrange(len(present))]
            if rng.random() < 0.5:
                d, a = rng.uniform(0, 5), rng.uniform(0, 2 * np.pi)
                ops.append(["relocate", pid, None, None, d, a])  # relative move, resolved below
            else:
                j = rng.randrange(len(c.ids))
                ops.append(["relocate", pid, c.x[j] + rng.gauss(0, 1), c.y[j] + rng.gauss(0, 1)])
    # resolve relative moves against the current position, then add lat/lon for H3
    cur = {pid: (float(x), float(y)) for pid, x, y in zip(c.ids, c.x, c.y)}
    for op in ops:
        if op[0] == "insert":
            cur[op[1]] = (op[2], op[3])
        elif op[0] == "delete":
            cur.pop(op[1])
        else:
            if op[2] is None:
                x0, y0 = cur[op[1]]
                op[2], op[3] = x0 + op[4] * np.cos(op[5]), y0 + op[4] * np.sin(op[5])
                del op[4:]
            cur[op[1]] = (op[2], op[3])
        if op[0] != "delete":
            xs.append(op[2])
            ys.append(op[3])
    lat, lon = corpus_mod.unproject(xs, ys)
    out, i = [], 0
    for op in ops:
        if op[0] == "delete":
            out.append(("delete", op[1]))
        else:
            out.append((op[0], op[1], float(op[2]), float(op[3]), float(lat[i]), float(lon[i])))
            i += 1
    return out


def replay(c, layouts, ops) -> list[dict]:
    """Apply the stream to each layout's counters, timing each op, then check against a full recount."""
    rows = []
    for lay in layouts:
        idx = windows.IncrementalCounts([lay])
        idx.bulk_load(c.ids, c.x, c.y, c.lat, c.lon)
        lat_ns: dict[str, list[int]] = {"insert": [], "delete": [], "relocate": []}
        adj: dict[str, list[int]] = {"insert": [], "delete": [], "relocate": []}
        for op in ops:
            before = idx.adjustments
            t0 = time.perf_counter_ns()
            if op[0] == "insert":
                idx.insert(op[1], *op[2:])
            elif op[0] == "delete":
                idx.delete(op[1])
            else:
                idx.relocate(op[1], *op[2:])
            lat_ns[op[0]].append(time.perf_counter_ns() - t0)
            adj[op[0]].append(idx.adjustments - before)
        t0 = time.perf_counter()
        recount = idx.recount()[0]
        rec_s = time.perf_counter() - t0
        rows.append({
            "layout": lay.name, "ops": len(ops), "matches_full_recount": recount == idx.counts[0],
            "full_recount_seconds": rec_s, "points_after": len(idx.points),
            "latency_us": {k: {"p50": statistics.median(v) / 1e3, "p99": float(np.percentile(v, 99)) / 1e3,
                               "mean": statistics.fmean(v) / 1e3} for k, v in lat_ns.items() if v},
            "adjustments": {k: {"min": min(v), "max": max(v), "mean": statistics.fmean(v)}
                            for k, v in adj.items() if v},
        })
    return rows


def replay_reference_bounds(c, ops, frame: str = "geo") -> dict:
    """The specification's bounds on the three overlapping scales together: 12 per insert or
    delete, at most 24 per relocation."""
    idx = windows.IncrementalCounts([windows.SquareLayout(w, True, frame) for w in windows.SCALES_MI])
    idx.bulk_load(c.ids, c.x, c.y, c.lat, c.lon)
    per = {"insert": [], "delete": [], "relocate": []}
    for op in ops:
        before = idx.adjustments
        if op[0] == "insert":
            idx.insert(op[1], *op[2:])
        elif op[0] == "delete":
            idx.delete(op[1])
        else:
            idx.relocate(op[1], *op[2:])
        per[op[0]].append(idx.adjustments - before)
    return {"matches_full_recount": idx.recount() == idx.counts,
            **{k: {"min": min(v), "max": max(v), "mean": statistics.fmean(v)} for k, v in per.items() if v}}


def evaluate_all(c, layouts, counts_by, fits) -> dict:
    scorer = evaluate.SquareScorer(c.x, c.y)
    out = {}
    for w in windows.SCALES_MI:
        t0 = time.perf_counter()
        ref = evaluate.scan_reference(c.x, c.y, scorer, w)
        ref_s = time.perf_counter() - t0
        res = {"reference": {str(n): {"sum": r["sum"], "top1": r["top1"], "walked": r["walked"]}
                             for n, r in ref.items()}, "reference_seconds": ref_s, "methods": {}}
        for lay in layouts:
            if w not in _layout_widths(lay):
                continue
            keys = [k for k, _ in sorted(counts_by[lay.name].items())]
            native = np.array([counts_by[lay.name][k] for k in keys])
            cx, cy = _centers(lay, keys)
            res["methods"][lay.name] = evaluate.score_candidates(cx, cy, native, scorer, w, ref)
        for f in fits:
            name = f"{f['method']}_k{f['k']}"
            res["methods"][name] = evaluate.score_candidates(f["centers"][:, 0], f["centers"][:, 1],
                                                             f["sizes"], scorer, w, ref)
        out[f"{w:g}"] = res
    return out


SQUARES = {"geo": "north-up: rows of meridian arc on GRS80, columns of longitude scaled to each row's "
                  "middle parallel, from 96W",
           "plane": "squares on the EPSG:5070 plane, anchored at its origin"}


def run(c, out_dir: Path, *, seed: int = 1, stream_ops: int = 20000, k_sweep=clusters.K_SWEEP,
        full_kmeans_max_k: int = 3000, data_dir: Path | None = None, frame: str = "geo") -> dict:
    """``data_dir``, when given, receives the grids themselves (``export.write``).

    ``frame`` picks the squares: ``"geo"`` (north-up, the default) or ``"plane"`` (the first
    implementation's Albers squares, to reproduce the 2026-11-29 results)."""
    t_start = time.perf_counter()
    layouts = windows.square_layouts(frame=frame) + h3cells.h3_layouts(windows.SCALES_MI)
    layout_rows, counts_by = build_layouts(c, layouts)
    exports = export.write(c, layouts, counts_by, _layout_widths, data_dir) if data_dir else None
    ops = update_stream(c, stream_ops, seed)
    stream_rows = replay(c, layouts, ops)
    bounds = replay_reference_bounds(c, ops, frame)
    fits = []
    for k in k_sweep:
        if k > len(c):
            continue
        fits.append(clusters.fit(c.x, c.y, k, minibatch=True, seed=seed))
        if k <= full_kmeans_max_k:
            fits.append(clusters.fit(c.x, c.y, k, minibatch=False, seed=seed))
    quality = evaluate_all(c, layouts, counts_by, fits)
    result = {
        "experiment": "001-spatial-density", "step": "grid overlays and first comparison",
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "corpus": {"source": c.source, "snapshot_date": c.snapshot_date, "points": len(c),
                   "exclusions": c.exclusions, "plane": corpus_mod.PLANE_CRS,
                   "units": "international miles", "origin": "EPSG:5070 natural origin (23N, 96W)",
                   "extent_mi": [float(c.x.min()), float(c.y.min()), float(c.x.max()), float(c.y.max())],
                   "distortion": corpus_mod.distortion(c.lat, c.lon), "squares": SQUARES[frame]},
        "settings": {"seed": seed, "stream_ops": stream_ops, "k_sweep": list(k_sweep),
                     "full_kmeans_max_k": full_kmeans_max_k, "minibatch_batch_size": clusters.BATCH_SIZE,
                     "duplicate_overlap": evaluate.DUPLICATE_OVERLAP, "top_n": list(evaluate.TOP_N)},
        "versions": _versions(), "environment": _environment(),
        "layouts": layout_rows, "top_windows": top_windows(c, counts_by, frame=frame),
        "stream": {"kind": "simulated (deterministic seed); the corpus has one snapshot, so no observed "
                           "changes yet", "ops": Counter(op[0] for op in ops), "reference_bounds": bounds,
                   "per_layout": stream_rows},
        "kmeans": [{k: v for k, v in f.items() if k not in ("centers", "sizes", "rms_mi")} |
                   {"size_max": int(f["sizes"].max()), "size_p50": float(np.median(f["sizes"])),
                    "rms_mi_p50": float(np.median(f["rms_mi"]))} for f in fits],
        "quality": quality,
        "exports": exports,
        "total_seconds": time.perf_counter() - t_start,
    }
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "grid-overlays.json").write_text(json.dumps(result, indent=1, default=_json))
    (out_dir / "grid-overlays.md").write_text(summary_markdown(result))
    return result


def _json(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(type(o))


def summary_markdown(r: dict) -> str:
    c = r["corpus"]
    L = ["# Experiment 001: grid overlays and first comparison", "",
         f"Corpus: {c['points']:,} structures, {c['source']}, snapshot {c['snapshot_date']}. "
         f"Plane {c['plane']} in {c['units']}, origin {c['origin']}. Generated {r['generated_at']}.", "",
         "Exclusions: " + ", ".join(f"{k} {v:,}" for k, v in c["exclusions"].items()) + ".", ""]
    if c.get("squares"):
        L += [f"Squares: {c['squares']}. Every method is still scored on the plane.", ""]
    d = c["distortion"]
    L += [f"Projection scale at the corpus points: meridional {d['meridional_scale']['min']:.4f} to "
          f"{d['meridional_scale']['max']:.4f}, parallel {d['parallel_scale']['min']:.4f} to "
          f"{d['parallel_scale']['max']:.4f}, areal {d['areal_scale']['min']:.6f} to {d['areal_scale']['max']:.6f}.", ""]
    L += ["## Layouts", "", "| layout | nominal area mi² | memberships | occupied | max | p99 | full count s (median) |",
          "|---|---:|---:|---:|---:|---:|---:|"]
    for row in r["layouts"]:
        L.append(f"| {row['layout']} | {row['nominal_area_mi2']:,.1f} | {row['memberships_per_point']} | "
                 f"{row['occupied']:,} | {row['count_max']:,} | {row['count_p99']:,.0f} | "
                 f"{statistics.median(row['full_count_seconds']):.3f} |")
    L += ["", "## Densest overlapping windows", ""]
    for w, rows in r["top_windows"].items():
        L.append(f"**{w} miles:** " + "; ".join(
            f"{x['count']:,} at {x['center_lat']}, {x['center_lon']} ({'/'.join(x['states'])})" for x in rows[:5]))
        L.append("")
    s = r["stream"]
    b = s["reference_bounds"]
    L += ["## Incremental updates", "",
          f"{sum(s['ops'].values()):,} simulated ops ({', '.join(f'{k} {v:,}' for k, v in s['ops'].items())}). "
          f"Three overlapping scales together: inserts {b['insert']['min']}–{b['insert']['max']} counter changes, "
          f"deletes {b['delete']['min']}–{b['delete']['max']}, relocations {b['relocate']['min']}–{b['relocate']['max']} "
          f"(mean {b['relocate']['mean']:.1f}). Matches a full recount: {b['matches_full_recount']}.", "",
          "| layout | matches recount | insert µs p50 | relocate µs p50 | changes per insert | per relocation (max) |",
          "|---|---|---:|---:|---:|---:|"]
    for row in s["per_layout"]:
        L.append(f"| {row['layout']} | {row['matches_full_recount']} | {row['latency_us']['insert']['p50']:.1f} | "
                 f"{row['latency_us']['relocate']['p50']:.1f} | {row['adjustments']['insert']['max']} | "
                 f"{row['adjustments']['relocate']['max']} |")
    L += ["", "## Common fixed-area objective", "",
          f"Each method's candidates scored by points in a square of the scale's width centred on each; "
          f"duplicates (≥{r['settings']['duplicate_overlap']:.0%} shared area) skipped. Capture = sum of the top-N "
          "distinct squares over the scan reference's; recall = share of the reference's top-N matched.", ""]
    for w, q in r["quality"].items():
        L += [f"### {w} miles", "", "| method | order | capture@10 | recall@10 | capture@100 | recall@100 | dupes walked@100 |",
              "|---|---|---:|---:|---:|---:|---:|"]
        for name, m in q["methods"].items():
            for order in ("native", "rescored"):
                a, b2 = m[order]["10"], m[order]["100"]
                L.append(f"| {name} | {order} | {a.get('capture', 0):.3f} | {a.get('recall', 0):.2f} | "
                         f"{b2.get('capture', 0):.3f} | {b2.get('recall', 0):.2f} | {b2['duplicates']:,} |")
        L.append("")
    L += [f"Total run time {r['total_seconds']:.0f} s. Versions: " +
          ", ".join(f"{k} {v}" for k, v in r["versions"].items()) + ".", ""]
    return "\n".join(L)
