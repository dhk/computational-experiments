"""H3 comparators: native cell counts and k=1 neighbourhood sums.

H3 cells are hexagons on the sphere, indexed from latitude and longitude, so
these layouts read ``lat``/``lon`` and ignore the plane. Their areas are not
the windows' areas, so resolutions are chosen by area against each window
width, following the specification:

- native counts: the resolution whose average cell area is nearest the window
  area on a log scale, plus the two resolutions that bracket it;
- neighbourhoods: a cell and its six neighbours (``grid_disk(cell, 1)``), at
  the resolution whose seven-cell footprint is nearest the window area.

Actual cell areas vary with position on the sphere, so occupied cells' real
areas are reported alongside, not just the published averages.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

KM2_PER_MI2 = 2.589988110336
DISK_CELLS = 7  # a hexagon and its six neighbours; no pentagons fall in the contiguous US


def _h3():
    import h3.api.basic_int as h3int
    return h3int


def avg_area_mi2(res: int) -> float:
    import h3
    return h3.average_hexagon_area(res, "km^2") / KM2_PER_MI2


def nearest_resolution(target_mi2: float, cells: int = 1) -> int:
    return min(range(16), key=lambda r: abs(math.log(cells * avg_area_mi2(r) / target_mi2)))


def bracket(target_mi2: float) -> tuple[int, int]:
    """The coarser resolution whose cells are at least the target area, and the next finer one."""
    coarse = max(r for r in range(16) if avg_area_mi2(r) >= target_mi2)
    return coarse, coarse + 1


@dataclass(frozen=True)
class H3Layout:
    """Native H3 counts (``disk=False``) or k=1 neighbourhood sums (``disk=True``)."""
    res: int
    disk: bool = False

    @property
    def name(self) -> str:
        return f"h3{'_disk' if self.disk else ''}_r{self.res}"

    @property
    def area(self) -> float:
        return (DISK_CELLS if self.disk else 1) * avg_area_mi2(self.res)

    def point_keys(self, x, y, lat: float, lon: float) -> tuple[int, ...]:
        h3 = _h3()
        cell = h3.latlng_to_cell(lat, lon, self.res)
        # In a neighbourhood layout a point counts towards every disk that
        # contains it: the disks centred on its own cell and on each neighbour.
        return tuple(h3.grid_disk(cell, 1)) if self.disk else (cell,)

    def array_keys(self, x, y, lat, lon) -> np.ndarray:
        h3 = _h3()
        cells = [h3.latlng_to_cell(a, b, self.res) for a, b in zip(np.asarray(lat).tolist(),
                                                                   np.asarray(lon).tolist())]
        if not self.disk:
            return np.array(cells, dtype=np.int64)[:, None]
        disks = {c: h3.grid_disk(c, 1) for c in set(cells)}
        if any(len(d) != DISK_CELLS for d in disks.values()):
            raise ValueError("a pentagon is in range; neighbourhoods would have six cells, not seven")
        return np.array([disks[c] for c in cells], dtype=np.int64)

    def center_latlng(self, key) -> tuple[float, float]:
        return _h3().cell_to_latlng(int(key))

    def actual_area_mi2(self, key) -> float:
        h3 = _h3()
        cells = h3.grid_disk(int(key), 1) if self.disk else [int(key)]
        return sum(h3.cell_area(c, "km^2") for c in cells) / KM2_PER_MI2


def h3_layouts(widths) -> list[H3Layout]:
    """Native layouts at the nearest and bracketing resolutions, and one disk layout, per width."""
    native, disk = set(), set()
    for w in widths:
        a = w * w
        native.add(nearest_resolution(a))
        native.update(bracket(a))
        disk.add(nearest_resolution(a, DISK_CELLS))
    return [H3Layout(r) for r in sorted(native)] + [H3Layout(r, True) for r in sorted(disk)]
