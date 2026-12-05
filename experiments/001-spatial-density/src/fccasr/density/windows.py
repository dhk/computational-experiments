"""Square windows, counted in full or maintained incrementally.

Reference geometry (Open Research Ledger #3):

=========  ==========  ===========
width, mi  area, mi²   stride, mi
=========  ==========  ===========
100        10,000      50
10         100         5
3          9           1.5
=========  ==========  ===========

Squares come in two frames.

**North-up (``frame="geo"``, the default).** Rows are bands of latitude and
columns are bands of longitude, so every edge runs north–south or east–west
and a cell draws as a square on a web map. Row ``j`` at stride ``s`` covers
the half-open band of meridian arc ``[j·s, j·s + w)`` miles north of the
equator, measured on GRS80 (the NAD83 ellipsoid), so each row is ``w`` miles
tall on the ground. The band edges are tabulated as latitudes once, and points
are assigned by comparing against that table, so the counting edges and the
drawn edges are the same numbers. Within that row, column ``i`` covers longitudes
``[λ0 + i·sλ, λ0 + i·sλ + wλ)`` from ``λ0`` = 96°W, where ``sλ`` and ``wλ``
are ``s`` and ``w`` miles along the row's middle parallel. A cell is therefore
``w`` miles tall and ``w`` miles wide at its middle, and within 0.1% of
``w²`` in area at these widths. Because ``sλ`` depends on the row, columns in
neighbouring rows of overlapping windows do not line up, but a point still
falls in exactly two rows (``⌊m/s⌋`` and one below) and two columns in each:
four windows per scale, twelve over the three.

**Projected (``frame="plane"``).** The first implementation: squares on the
NAD83 / Conus Albers plane (see ``corpus``). Window ``(i, j)`` covers
``[i·s, i·s + 2s) × [j·s, j·s + 2s)`` miles from the plane's origin. The map
draws these turned by the projection's meridian convergence (up to about 16°
on the coasts) and their sides are up to about 1% off on the ground. Kept to
reproduce the 2026-11-29 results.

In both frames the non-overlapping comparator is the same idea with stride
equal to width, one membership per scale. The lattice is unbounded, so there
are no edge windows to special-case; a window exists once a point falls in it.

Every layout (here and in ``h3cells``) answers the same two questions, which is
all the counting code needs: which keys a single point belongs to, and the same
for a whole array of points.
"""

from __future__ import annotations

import bisect
import functools
import heapq
import math
from dataclasses import dataclass

import numpy as np

SCALES_MI = (100.0, 10.0, 3.0)
FRAMES = ("geo", "plane")
_OFF = 1 << 20          # lattice indices are shifted to be non-negative before packing
_SHIFT = 1 << 21


def pack(i, j):
    """Pack lattice indices into one integer key (works on ints and NumPy arrays)."""
    return (i + _OFF) * _SHIFT + (j + _OFF)


def unpack(key) -> tuple[int, int]:
    key = int(key)
    return key // _SHIFT - _OFF, key % _SHIFT - _OFF


def unpack_many(keys) -> tuple[np.ndarray, np.ndarray]:
    k = np.asarray(keys, dtype=np.int64)
    return k // _SHIFT - _OFF, k % _SHIFT - _OFF

# GRS80, the NAD83 ellipsoid. Distances in international miles.
METRES_PER_MILE = 1609.344
A_MI = 6378137.0 / METRES_PER_MILE
FLATTENING = 1 / 298.257222101
E2 = FLATTENING * (2 - FLATTENING)
LON0 = -96.0  # columns are counted from here, the Albers plane's central meridian

_E4, _E6 = E2 * E2, E2 * E2 * E2
_M0 = 1 - E2 / 4 - 3 * _E4 / 64 - 5 * _E6 / 256
_M2 = 3 * E2 / 8 + 3 * _E4 / 32 + 45 * _E6 / 1024
_M4 = 15 * _E4 / 256 + 45 * _E6 / 1024
_M6 = 35 * _E6 / 3072
_E1 = (1 - math.sqrt(1 - E2)) / (1 + math.sqrt(1 - E2))


def meridian_arc(lat):
    """Miles along the meridian from the equator to ``lat`` (degrees), on GRS80 (Snyder 1987, eq. 3-21)."""
    p = np.radians(np.asarray(lat, dtype=float))
    return A_MI * (_M0 * p - _M2 * np.sin(2 * p) + _M4 * np.sin(4 * p) - _M6 * np.sin(6 * p))


def footpoint(m):
    """Latitude (degrees) at ``m`` miles along the meridian from the equator (Snyder 1987, eqs. 3-24, 3-26)."""
    mu = np.asarray(m, dtype=float) / (A_MI * _M0)
    e1 = _E1
    p = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * np.sin(2 * mu)
         + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * np.sin(4 * mu)
         + (151 * e1 ** 3 / 96) * np.sin(6 * mu) + (1097 * e1 ** 4 / 512) * np.sin(8 * mu))
    return np.degrees(p)


def miles_per_degree_lon(lat):
    """Miles along the parallel per degree of longitude at ``lat`` (degrees), on GRS80."""
    p = np.radians(np.asarray(lat, dtype=float))
    return np.radians(1.0) * A_MI * np.cos(p) / np.sqrt(1 - E2 * np.sin(p) ** 2)


@dataclass(frozen=True)
class _RowTable:
    j_min: int
    edges: np.ndarray   # latitude where band j_min + k starts, for every band pole to pole
    mid: np.ndarray     # middle latitude of the window row starting at band j_min + k
    sl: np.ndarray      # degrees of longitude per stride in that window row
    edges_list: list
    sl_list: list


@functools.lru_cache(maxsize=None)
def _row_table(stride: float, width: float) -> _RowTable:
    quarter = float(meridian_arc(90.0))
    j_min = math.floor(-quarter / stride) - 4
    j = np.arange(j_min, math.ceil(quarter / stride) + 5, dtype=np.int64)
    edges = footpoint(j * stride)
    mid = footpoint(j * stride + width / 2)
    with np.errstate(divide="ignore"):
        sl = stride / miles_per_degree_lon(mid)
    assert np.all(np.diff(edges) > 0)
    return _RowTable(j_min, edges, mid, sl, edges.tolist(), sl.tolist())


@dataclass(frozen=True)
class SquareLayout:
    """Overlapping windows (``overlap=True``) or a plain grid at one width, in miles.

    ``frame`` is ``"geo"`` (north-up, the default) or ``"plane"`` (squares on the Albers plane).
    """
    width: float
    overlap: bool
    frame: str = "geo"

    def __post_init__(self):
        if self.frame not in FRAMES:
            raise ValueError(f"frame must be one of {FRAMES}, not {self.frame!r}")

    @property
    def name(self) -> str:
        return f"{'overlap' if self.overlap else 'grid'}_{self.width:g}mi"

    @property
    def stride(self) -> float:
        return self.width / 2 if self.overlap else self.width

    @property
    def offsets(self) -> tuple[tuple[int, int], ...]:
        return ((0, 0), (-1, 0), (0, -1), (-1, -1)) if self.overlap else ((0, 0),)

    @property
    def area(self) -> float:
        return self.width * self.width

    # North-up frame. Row edges are tabulated once per stride: band b starts at the latitude whose
    # meridian arc is b·stride. Both the scalar and the array path assign rows by comparing against
    # the same table and columns by the same single division, so a point always gets the same keys
    # one at a time as in a full count, and the drawn edges are exactly the counting edges.
    def _rows(self) -> "_RowTable":
        return _row_table(self.stride, self.width)

    def row_middle_lat(self, j):
        t = self._rows()
        return t.mid[np.asarray(j, dtype=np.int64) - t.j_min]

    def lon_stride(self, j):
        """Degrees of longitude per stride in window row ``j``."""
        t = self._rows()
        return t.sl[np.asarray(j, dtype=np.int64) - t.j_min]

    def point_keys(self, x: float, y: float, lat=None, lon=None) -> tuple[int, ...]:
        if self.frame == "geo":
            if lat is None or lon is None:
                raise ValueError("north-up squares need latitude and longitude")
            t = self._rows()
            b = bisect.bisect_right(t.edges_list, lat) - 1
            out = []
            for di, dj in self.offsets:
                r = b + dj
                out.append(pack(math.floor((lon - LON0) / t.sl_list[r]) + di, r + t.j_min))
            return tuple(out)
        i, j = math.floor(x / self.stride), math.floor(y / self.stride)
        return tuple(pack(i + di, j + dj) for di, dj in self.offsets)

    def array_keys(self, x, y, lat=None, lon=None) -> np.ndarray:
        if self.frame == "geo":
            if lat is None or lon is None:
                raise ValueError("north-up squares need latitude and longitude")
            t = self._rows()
            b = np.searchsorted(t.edges, np.asarray(lat, dtype=float), side="right") - 1
            dl = np.asarray(lon, dtype=float) - LON0
            return np.stack([pack(np.floor(dl / t.sl[b + dj]).astype(np.int64) + di, b + dj + t.j_min)
                             for di, dj in self.offsets], axis=1)
        i = np.floor(np.asarray(x) / self.stride).astype(np.int64)
        j = np.floor(np.asarray(y) / self.stride).astype(np.int64)
        return np.stack([pack(i + di, j + dj) for di, dj in self.offsets], axis=1)

    def bounds(self, key) -> tuple[float, float, float, float]:
        """Plane frame: ``(x0, y0, x1, y1)`` in miles; closed at x0, y0 and open at x1, y1."""
        if self.frame != "plane":
            raise ValueError("bounds() is in plane miles; use bounds_latlng() for north-up squares")
        i, j = unpack(key)
        x0, y0 = i * self.stride, j * self.stride
        return x0, y0, x0 + self.width, y0 + self.width

    def bounds_latlng(self, key) -> tuple[float, float, float, float]:
        """North-up frame: ``(south, west, north, east)`` in degrees; closed south and west, open north and east."""
        s, w, n, e = self.bounds_latlng_many([key])
        return float(s[0]), float(w[0]), float(n[0]), float(e[0])

    def bounds_latlng_many(self, keys) -> tuple[np.ndarray, ...]:
        """``bounds_latlng`` for many keys at once: arrays of south, west, north, east."""
        if self.frame != "geo":
            raise ValueError("bounds_latlng() is for north-up squares; use bounds() on the plane")
        i, j = unpack_many(keys)
        t = self._rows()
        r = j - t.j_min
        sl = t.sl[r]
        west = LON0 + i * sl
        return t.edges[r], west, t.edges[r + round(self.width / self.stride)], west + sl * (self.width / self.stride)

    def center(self, key) -> tuple[float, float]:
        x0, y0, x1, y1 = self.bounds(key)
        return (x0 + x1) / 2, (y0 + y1) / 2

    def center_latlng(self, key) -> tuple[float, float]:
        """North-up frame: the middle of the cell, on its row's middle parallel."""
        lat, lon = self.centers_latlng([key])
        return float(lat[0]), float(lon[0])

    def centers_latlng(self, keys) -> tuple[np.ndarray, np.ndarray]:
        i, j = unpack_many(keys)
        t = self._rows()
        sl = t.sl[j - t.j_min]
        return t.mid[j - t.j_min], LON0 + i * sl + sl * (self.width / self.stride) / 2

    def contains(self, key, lat, lon) -> np.ndarray:
        """North-up frame: which points fall in the cell, by the same half-open rule as the counts."""
        return np.isin(self.array_keys(None, None, lat, lon), [key]).any(axis=1)


def square_layouts(scales=SCALES_MI, frame: str = "geo") -> list[SquareLayout]:
    return [SquareLayout(w, True, frame) for w in scales] + [SquareLayout(w, False, frame) for w in scales]


def full_counts(layout, x, y, lat=None, lon=None) -> dict[int, int]:
    """Count every point into the layout from scratch."""
    keys = layout.array_keys(x, y, lat, lon).ravel()
    u, c = np.unique(keys, return_counts=True)
    return dict(zip(u.tolist(), c.tolist()))


def top(counts: dict[int, int], n: int) -> list[tuple[int, int]]:
    """The n largest ``(key, count)``, ties broken by key so results are reproducible."""
    return heapq.nlargest(n, counts.items(), key=lambda kv: (kv[1], -kv[0]))


class IncrementalCounts:
    """Counters for several layouts, kept current under insert, delete and relocate.

    ``adjustments`` counts every counter change, so the specification's bounds
    can be checked: twelve per insert or delete for the three overlapping
    scales, at most twenty-four per relocation.
    """

    def __init__(self, layouts):
        self.layouts = list(layouts)
        self.counts: list[dict[int, int]] = [{} for _ in self.layouts]
        self.points: dict[str, tuple[float, float, float | None, float | None]] = {}
        self.adjustments = 0

    def _keys(self, p) -> list[tuple[int, ...]]:
        return [lay.point_keys(*p) for lay in self.layouts]

    def _bump(self, li: int, key: int, delta: int) -> None:
        c = self.counts[li]
        v = c.get(key, 0) + delta
        if v:
            c[key] = v
        else:
            del c[key]
        self.adjustments += 1

    def insert(self, pid: str, x: float, y: float, lat=None, lon=None) -> None:
        if pid in self.points:
            raise KeyError(f"{pid} is already present")
        p = (x, y, lat, lon)
        self.points[pid] = p
        for li, keys in enumerate(self._keys(p)):
            for k in keys:
                self._bump(li, k, 1)

    def delete(self, pid: str) -> None:
        p = self.points.pop(pid)
        for li, keys in enumerate(self._keys(p)):
            for k in keys:
                self._bump(li, k, -1)

    def relocate(self, pid: str, x: float, y: float, lat=None, lon=None) -> None:
        old = self.points[pid]
        new = (x, y, lat, lon)
        self.points[pid] = new
        for li, (ko, kn) in enumerate(zip(self._keys(old), self._keys(new))):
            so, sn = set(ko), set(kn)
            for k in so - sn:
                self._bump(li, k, -1)
            for k in sn - so:
                self._bump(li, k, 1)

    def bulk_load(self, ids, x, y, lat=None, lon=None) -> None:
        """Load a starting corpus by full count (the same result as inserting one by one)."""
        n = len(ids)
        lat = [None] * n if lat is None else lat
        lon = [None] * n if lon is None else lon
        for pid, a, b, c, d in zip(ids, x, y, lat, lon):
            self.points[pid] = (float(a), float(b), None if c is None else float(c),
                                None if d is None else float(d))
        self.counts = [full_counts(lay, x, y, lat, lon) for lay in self.layouts]

    def recount(self) -> list[dict[int, int]]:
        """Full recount of the current points, to check the incremental counters against."""
        if not self.points:
            return [{} for _ in self.layouts]
        cols = list(zip(*self.points.values()))
        x, y = np.array(cols[0], dtype=float), np.array(cols[1], dtype=float)
        lat = None if cols[2][0] is None else np.array(cols[2], dtype=float)
        lon = None if cols[3][0] is None else np.array(cols[3], dtype=float)
        return [full_counts(lay, x, y, lat, lon) for lay in self.layouts]
