"""Reference windows: boundary rules, membership counts and incremental updates against a full recount."""

from __future__ import annotations

import random

import numpy as np
import pytest

pytest.importorskip("pyproj")
pytest.importorskip("h3")

from fccasr.density import corpus, evaluate, h3cells, windows
from fccasr.density.windows import (
    IncrementalCounts,
    SquareLayout,
    unpack,
)


def test_reference_geometry():
    lays = {lay.name: lay for lay in windows.square_layouts()}
    assert [(lays[f"overlap_{w}mi"].width, lays[f"overlap_{w}mi"].stride) for w in (100, 10, 3)] == \
        [(100, 50), (10, 5), (3, 1.5)]
    assert lays["overlap_3mi"].area == 9 and lays["grid_100mi"].stride == 100


@pytest.mark.parametrize("w", windows.SCALES_MI)
def test_each_point_in_exactly_four_windows_that_contain_it(w):
    lay = SquareLayout(w, True)
    rng = random.Random(7)
    for _ in range(2000):
        x, y = rng.uniform(-2000, 2000), rng.uniform(-2000, 2000)
        keys = lay.point_keys(x, y)
        assert len(set(keys)) == 4
        for k in keys:
            x0, y0, x1, y1 = lay.bounds(k)
            assert x0 <= x < x1 and y0 <= y < y1
        # and no neighbouring window outside those four contains it
        i, j = unpack(keys[0])
        for di in (-2, 1):
            for dj in (-2, -1, 0, 1):
                x0, y0, x1, y1 = SquareLayout(w, True).bounds(windows.pack(i + di, j + dj))
                assert not (x0 <= x < x1 and y0 <= y < y1)


def test_half_open_boundaries_and_negative_coordinates():
    lay = SquareLayout(3, True)  # stride 1.5
    # exactly on a stride line: belongs to the window starting there, not the one ending there
    keys = {unpack(k) for k in lay.point_keys(3.0, -1.5)}
    assert keys == {(2, -1), (1, -1), (2, -2), (1, -2)}
    assert {unpack(k) for k in lay.point_keys(-0.0001, 0.0)} == {(-1, 0), (-2, 0), (-1, -1), (-2, -1)}
    # the origin corner: windows starting at 0 and at -1.5 on each axis
    assert {unpack(k) for k in lay.point_keys(0.0, 0.0)} == {(0, 0), (-1, 0), (0, -1), (-1, -1)}
    g = SquareLayout(10, False)
    assert {unpack(k) for k in g.point_keys(10.0, -10.0)} == {(1, -1)}
    assert {unpack(k) for k in g.point_keys(9.999, -10.001)} == {(0, -2)}


def test_array_and_point_keys_agree():
    rng = np.random.default_rng(3)
    x, y = rng.uniform(-1500, 1500, 500), rng.uniform(-200, 1600, 500)
    x[:50] = np.round(x[:50] / 1.5) * 1.5  # on stride lines
    for lay in windows.square_layouts():
        arr = lay.array_keys(x, y)
        for n in range(len(x)):
            assert tuple(arr[n].tolist()) == lay.point_keys(float(x[n]), float(y[n]))


def _stream(rng, idx, n_ops, lat_lon=None):
    present = list(idx.points)
    for t in range(n_ops):
        r = rng.random()
        if r < 0.35 or not present:
            x, y = rng.uniform(-50, 50), rng.uniform(-50, 50)
            if rng.random() < 0.2:
                x, y = round(x / 1.5) * 1.5, round(y / 1.5) * 1.5
            pid = f"n{t}"
            idx.insert(pid, x, y, *(lat_lon(x, y) if lat_lon else ()))
            present.append(pid)
        elif r < 0.65:
            pid = present.pop(rng.randrange(len(present)))
            idx.delete(pid)
        else:
            pid = present[rng.randrange(len(present))]
            x0, y0 = idx.points[pid][:2]
            x, y = (x0 + rng.uniform(-2, 2), y0 + rng.uniform(-2, 2)) if rng.random() < 0.5 else \
                (rng.uniform(-50, 50), rng.uniform(-50, 50))
            idx.relocate(pid, x, y, *(lat_lon(x, y) if lat_lon else ()))


def test_incremental_matches_full_recount_and_respects_bounds():
    rng = random.Random(11)
    idx = IncrementalCounts([SquareLayout(w, True) for w in windows.SCALES_MI])
    xs = [rng.uniform(-50, 50) for _ in range(300)]
    ys = [rng.uniform(-50, 50) for _ in range(300)]
    idx.bulk_load([f"p{i}" for i in range(300)], np.array(xs), np.array(ys))
    assert idx.counts == idx.recount()
    for _ in range(10):
        before = idx.adjustments
        idx.insert("probe", 1.0, 2.0)
        assert idx.adjustments - before == 12
        before = idx.adjustments
        idx.relocate("probe", 40.0, -33.0)
        assert idx.adjustments - before <= 24
        before = idx.adjustments
        idx.relocate("probe", 40.1, -33.1)  # a short move shares windows, so fewer changes
        assert idx.adjustments - before < 24
        idx.delete("probe")
    _stream(rng, idx, 3000)
    assert idx.counts == idx.recount()
    assert all(v > 0 for c in idx.counts for v in c.values())


def test_incremental_from_empty_equals_bulk_load():
    rng = np.random.default_rng(5)
    x, y = rng.uniform(-300, 300, 400), rng.uniform(-300, 300, 400)
    ids = [str(i) for i in range(400)]
    a = IncrementalCounts(windows.square_layouts())
    for pid, u, v in zip(ids, x, y):
        a.insert(pid, float(u), float(v))
    b = IncrementalCounts(windows.square_layouts())
    b.bulk_load(ids, x, y)
    assert a.counts == b.counts
    for pid in ids:
        a.delete(pid)
    assert all(c == {} for c in a.counts)


def test_h3_layouts_incremental_and_resolutions():
    assert h3cells.nearest_resolution(10_000) == 3 and h3cells.bracket(10_000) == (2, 3)
    assert h3cells.nearest_resolution(100) == 5 and h3cells.nearest_resolution(9) == 6
    assert h3cells.nearest_resolution(10_000, 7) == 4
    lays = [h3cells.H3Layout(6), h3cells.H3Layout(6, disk=True)]
    rng = random.Random(2)

    def lat_lon(x, y):  # a small patch round Kansas City, plane miles to degrees
        return 39.0 + y / 69.0, -94.5 + x / 53.7

    idx = IncrementalCounts(lays)
    for i in range(200):
        x, y = rng.uniform(-50, 50), rng.uniform(-50, 50)
        idx.insert(f"p{i}", x, y, *lat_lon(x, y))
    _stream(rng, idx, 1500, lat_lon)
    assert idx.counts == idx.recount()
    total = len(idx.points)
    assert sum(idx.counts[0].values()) == total
    assert sum(idx.counts[1].values()) == 7 * total


def test_corpus_filters_and_projection():
    rows = [{"registration_number": "1", "latitude": 39.0997, "longitude": -94.5786, "state": "MO"},
            {"registration_number": "1", "latitude": 39.0, "longitude": -94.0, "state": "MO"},
            {"registration_number": "2", "latitude": 61.2, "longitude": -149.9, "state": "AK"},
            {"registration_number": "3", "latitude": None, "longitude": -94.0, "state": "KS"},
            {"registration_number": "4", "latitude": 3.9, "longitude": -94.0, "state": "KS"},
            {"registration_number": "5", "latitude": 23.0, "longitude": -96.0, "state": "TX"}]
    c = corpus.from_rows(rows, "2026-11-29", "test")
    assert c.ids == ["1"]
    assert c.exclusions == {"duplicate_id": 1, "missing_coordinates": 1, "outside_conus_state": 1,
                            "outside_envelope": 2, "input_rows": 6}
    # the projection's origin is 23N 96W
    x, y = corpus.project([23.0], [-96.0])
    assert abs(x[0]) < 1e-6 and abs(y[0]) < 1e-6
    lat, lon = corpus.unproject(c.x, c.y)
    assert abs(lat[0] - 39.0997) < 1e-9 and abs(lon[0] + 94.5786) < 1e-9


def test_scorer_and_duplicate_suppression():
    x = np.array([0.0, 0.5, 1.0, 20.0, 20.2, 50.0])
    y = np.zeros(6)
    s = evaluate.SquareScorer(x, y)
    assert s.count([0.5], [0.0], 3).tolist() == [3]
    assert s.count([20.1], [0.0], 3).tolist() == [2]
    # squares 1.5 apart at width 3 share 50% of their area: duplicates; 3 apart share none
    assert evaluate.overlap_fraction(1.5, 0, 3) == 0.5 and evaluate.overlap_fraction(1.5, 1.5, 3) == 0.25
    cx, cy = np.array([0.0, 1.5, 3.0, 20.0]), np.zeros(4)
    kept, walked = evaluate.distinct(cx, cy, [0, 1, 2, 3], 3, 10)
    assert kept == [0, 2, 3] and walked == 4
    ref = evaluate.scan_reference(x, y, s, 3, top_n=(2,))
    assert ref[2]["sum"] == 5
