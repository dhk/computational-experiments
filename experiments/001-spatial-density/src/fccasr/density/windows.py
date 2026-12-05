"""Square windows on the projected plane, counted in full or maintained incrementally.

Reference geometry (Open Research Ledger #3):

=========  ==========  ===========
width, mi  area, mi²   stride, mi
=========  ==========  ===========
100        10,000      50
10         100         5
3          9           1.5
=========  ==========  ===========

Window ``(i, j)`` at stride ``s`` covers the half-open square
``[i·s, i·s + 2s) × [j·s, j·s + 2s)`` on the plane, measured from the plane's
origin (see ``corpus``). A point at ``(x, y)`` therefore belongs to exactly the
four windows ``i ∈ {⌊x/s⌋, ⌊x/s⌋ − 1}``, ``j ∈ {⌊y/s⌋, ⌊y/s⌋ − 1}``: twelve
memberships over the three scales. The lattice is unbounded, so there are no
edge windows to special-case; a window exists once a point falls in it.

The non-overlapping comparator is the same idea with stride equal to width:
cell ``(i, j)`` covers ``[i·w, i·w + w) × [j·w, j·w + w)``, one membership per
scale.

Every layout (here and in ``h3cells``) answers the same two questions, which is
all the counting code needs: which keys a single point belongs to, and the same
for a whole array of points.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass

import numpy as np

SCALES_MI = (100.0, 10.0, 3.0)
_OFF = 1 << 20          # lattice indices are shifted to be non-negative before packing
_SHIFT = 1 << 21


def pack(i, j):
    """Pack lattice indices into one integer key (works on ints and NumPy arrays)."""
    return (i + _OFF) * _SHIFT + (j + _OFF)


def unpack(key) -> tuple[int, int]:
    key = int(key)
    return key // _SHIFT - _OFF, key % _SHIFT - _OFF


@dataclass(frozen=True)
class SquareLayout:
    """Overlapping windows (``overlap=True``) or a plain grid at one width, in miles."""
    width: float
    overlap: bool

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

    def point_keys(self, x: float, y: float, lat=None, lon=None) -> tuple[int, ...]:
        i, j = math.floor(x / self.stride), math.floor(y / self.stride)
        return tuple(pack(i + di, j + dj) for di, dj in self.offsets)

    def array_keys(self, x: np.ndarray, y: np.ndarray, lat=None, lon=None) -> np.ndarray:
        i = np.floor(np.asarray(x) / self.stride).astype(np.int64)
        j = np.floor(np.asarray(y) / self.stride).astype(np.int64)
        return np.stack([pack(i + di, j + dj) for di, dj in self.offsets], axis=1)

    def bounds(self, key) -> tuple[float, float, float, float]:
        """``(x0, y0, x1, y1)`` in miles; the square is closed at x0, y0 and open at x1, y1."""
        i, j = unpack(key)
        x0, y0 = i * self.stride, j * self.stride
        return x0, y0, x0 + self.width, y0 + self.width

    def center(self, key) -> tuple[float, float]:
        x0, y0, x1, y1 = self.bounds(key)
        return (x0 + x1) / 2, (y0 + y1) / 2


def square_layouts(scales=SCALES_MI) -> list[SquareLayout]:
    return [SquareLayout(w, True) for w in scales] + [SquareLayout(w, False) for w in scales]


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
