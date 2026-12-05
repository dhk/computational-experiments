"""The common fixed-area discovery objective every method is scored on.

Each method proposes candidate places, each with a centre on the plane: a
window's or grid cell's centre, an H3 cell's centre, a K-means centroid. A
candidate is scored by the number of corpus points in the closed square of the
scale's width centred on it, whatever shape the method itself used.

Candidates are walked in order and a candidate is a duplicate of an earlier
kept one when their squares share at least ``DUPLICATE_OVERLAP`` of their area.
The number of duplicates walked past before ``n`` distinct places are found is
the consolidation cost. This matching rule is fixed before any results are
seen.

The yardstick is a scan: a square centred on every corpus point, ranked by
count and deduplicated the same way. It approximates the best squares to be
found (the true maximum can sit between points), so capture ratios slightly
above 1 are possible.
"""

from __future__ import annotations

import math

import numpy as np

DUPLICATE_OVERLAP = 0.25
TOP_N = (10, 100, 1000)


class SquareScorer:
    def __init__(self, x: np.ndarray, y: np.ndarray):
        from scipy.spatial import cKDTree
        self.tree = cKDTree(np.column_stack([x, y]))

    def count(self, cx, cy, width: float) -> np.ndarray:
        """Points within the closed width × width square centred on each (cx, cy)."""
        c = np.column_stack([np.asarray(cx, dtype=float), np.asarray(cy, dtype=float)])
        if not len(c):
            return np.zeros(0, dtype=np.int64)
        return np.asarray(self.tree.query_ball_point(c, r=width / 2, p=np.inf, return_length=True),
                          dtype=np.int64)


def overlap_fraction(dx: float, dy: float, width: float) -> float:
    return max(0.0, 1 - abs(dx) / width) * max(0.0, 1 - abs(dy) / width)


def distinct(cx, cy, order, width: float, n: int) -> tuple[list[int], int]:
    """Greedy duplicate suppression: the first n candidates (in ``order``) whose squares
    share less than DUPLICATE_OVERLAP of their area with any kept square.

    Returns the kept candidate indexes and how many candidates were walked.
    """
    kept: list[int] = []
    grid: dict[tuple[int, int], list[int]] = {}
    walked = 0
    for idx in order:
        walked += 1
        x, y = float(cx[idx]), float(cy[idx])
        gi, gj = math.floor(x / width), math.floor(y / width)
        dup = False
        for a in (gi - 1, gi, gi + 1):
            for b in (gj - 1, gj, gj + 1):
                for k in grid.get((a, b), ()):
                    if overlap_fraction(x - cx[k], y - cy[k], width) >= DUPLICATE_OVERLAP:
                        dup = True
                        break
                if dup:
                    break
            if dup:
                break
        if dup:
            continue
        kept.append(int(idx))
        grid.setdefault((gi, gj), []).append(int(idx))
        if len(kept) >= n:
            break
    return kept, walked


def rank(native: np.ndarray, tiebreak: np.ndarray | None = None) -> np.ndarray:
    """Indexes by descending score; ties by ascending ``tiebreak`` (or position)."""
    tb = np.arange(len(native)) if tiebreak is None else tiebreak
    return np.lexsort((tb, -np.asarray(native)))


def score_candidates(cx, cy, native, scorer: SquareScorer, width: float, reference: dict | None,
                     top_n=TOP_N) -> dict:
    """Score one method's candidates at one width, in its own order and re-ranked by square count."""
    cx, cy, native = np.asarray(cx, dtype=float), np.asarray(cy, dtype=float), np.asarray(native)
    sq = scorer.count(cx, cy, width)
    out = {"candidates": len(cx)}
    for label, order in (("native", rank(native)), ("rescored", rank(sq))):
        res = {}
        for n in top_n:
            kept, walked = distinct(cx, cy, order, width, n)
            counts = sq[kept]
            r = {"distinct": len(kept), "walked": walked, "duplicates": walked - len(kept),
                 "sum": int(counts.sum()), "top1": int(counts.max()) if len(counts) else 0}
            if reference is not None:
                ref = reference[n]
                r["capture"] = r["sum"] / ref["sum"] if ref["sum"] else None
                r["recall"] = _recall(ref["cx"], ref["cy"], cx[kept], cy[kept], width)
            res[str(n)] = r
        out[label] = res
    return out


def _recall(rx, ry, mx, my, width: float) -> float:
    """Share of the reference squares matched by any of the method's squares."""
    if not len(rx):
        return 0.0
    grid: dict[tuple[int, int], list[int]] = {}
    for k, (a, b) in enumerate(zip(mx, my)):
        grid.setdefault((math.floor(a / width), math.floor(b / width)), []).append(k)
    hit = 0
    for a, b in zip(rx, ry):
        gi, gj = math.floor(a / width), math.floor(b / width)
        if any(overlap_fraction(a - mx[k], b - my[k], width) >= DUPLICATE_OVERLAP
               for u in (gi - 1, gi, gi + 1) for v in (gj - 1, gj, gj + 1) for k in grid.get((u, v), ())):
            hit += 1
    return hit / len(rx)


def scan_reference(x, y, scorer: SquareScorer, width: float, top_n=TOP_N) -> dict:
    """Squares centred on every point, ranked by count, deduplicated: the yardstick."""
    sq = scorer.count(x, y, width)
    order = rank(sq)
    out = {}
    for n in top_n:
        kept, walked = distinct(x, y, order, width, n)
        out[n] = {"sum": int(sq[kept].sum()), "top1": int(sq[kept].max()),
                  "cx": np.asarray(x)[kept], "cy": np.asarray(y)[kept], "counts": sq[kept],
                  "walked": walked}
    return out
