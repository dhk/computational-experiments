# Experiment 001: grid overlays and the first comparison

Status: first implementation, 2026-12-05. Specification: [Open Research Ledger #3](https://github.com/dhk/open-research-ledger/issues/3). Code: `src/fccasr/density/`. Command: `uv run fccasr density`.

This note records the choices the specification leaves open, so the results can be read and reproduced. Each is a default that can change; the results file records the settings it ran with.

## Corpus

- **Points:** every registration in the gold snapshot with coordinates, whatever its status (constructed, granted, terminated, cancelled, dismantled). The specification puts registration semantics out of scope; dismantled and terminated registrations are under 0.2% of the corpus.
- **Scope:** the contiguous US, meaning the 48 states and DC by the structure's state code, plus a coarse latitude/longitude envelope to catch miscoded coordinates. Alaska, Hawaii, Puerto Rico, territories and unknown codes are excluded and counted.
- **Plane:** NAD83 / Conus Albers (EPSG:5070), equal area, from NAD83 geographic (EPSG:4269), the datum ASR publishes. Units are international miles (1,609.344 m). The origin is the projection's own natural origin, 23°N 96°W, with zero false easting and northing.
- **Distortion:** area is exact. Linear scale at the corpus points runs 0.986 to 1.010 along meridians and 0.990 to 1.014 along parallels, so a nominal 100-mile window is between about 98.6 and 101.4 miles on the ground in either direction.

## Reference windows

Widths 100, 10 and 3 miles at stride half the width. Window `(i, j)` covers the half-open square `[i·s, i·s + 2s) × [j·s, j·s + 2s)`, so a point on a stride line belongs to the windows that start there. Each point belongs to four windows per scale, twelve in all. Inserts and deletes change exactly twelve counters; a relocation changes at most twenty-four, fewer when the old and new positions share windows. Both bounds are checked in the tests and on the update stream.

The plain grid uses the same widths with stride equal to width.

## Comparators

- **H3, native:** for each window area, the resolution whose average cell area is nearest on a log scale, plus the two that bracket it: resolutions 2 and 3 for 100 miles, 4 and 5 for 10, 6 and 7 for 3. Occupied cells' real areas are reported, because H3 areas vary over the sphere.
- **H3 neighbourhoods:** the k=1 disk (a cell and its six neighbours) at the resolution whose seven-cell footprint is nearest the window area: 4 for 100 miles (about 4,800 mi², half the window), 6 for 10 (about 98 mi²) and 7 for 3 (about 14 mi²). Maintained incrementally: seven counter changes per insert.
- **K-means:** full K-means (one initialisation) and MiniBatch K-means (batch 4,096, three initialisations), seed 1, on the plane. k is swept over 100, 300, 1,000, 3,000 and 10,000 (full K-means up to 3,000). A MiniBatch fit at k=30,000 ran past six minutes on the development machine and was dropped. Every k is reported; picking the best k afterwards favours K-means.

## The common objective

Each method's candidates (window and cell centres, H3 cell centres, centroids) are scored by the number of points in the closed square of the scale's width centred on them. Candidates are walked in the method's own order (**native**: window count, cell count, disk sum, cluster size) and, separately, re-ranked by that square count (**rescored**). A candidate whose square shares at least 25% of its area with an already kept square is a duplicate and skipped; the number skipped is the consolidation cost. Two diagonally adjacent overlapping windows share exactly 25%, so they count as duplicates.

The yardstick is a scan: a square centred on every corpus point, ranked and deduplicated the same way. It approximates, and does not bound, the best squares. **Capture@N** is the sum of a method's top N distinct squares over the scan's. **Recall@N** is the share of the scan's top N matched (25% shared area) by the method's top N.

Rescored order uses the common objective to choose among a method's candidates, so a method that proposes many candidates (H3 disks, large-k K-means) gains from it. Native order is what each method surfaces by itself; for the square layouts the two orders coincide.

This is not yet the discovery-quality evaluation the specification calls for, which injects synthetic clusters with known locations. It shows how each method's top places on the real corpus compare with the densest squares there.

## Update stream

The corpus has one snapshot, so `fact_registration_change` is empty and there are no observed changes to replay. The stream is simulated and labelled as such: 20,000 operations from seed 1, about 30% inserts near existing structures, 30% deletes and 40% relocations (half short moves under 5 miles, half anywhere), with some inserts placed exactly on stride lines. Every layout's incremental counts are compared with a full recount at the end.

## Outputs

Each run writes `grid_cells.parquet`, every occupied cell of every layout (1,235,654 rows, about 120 MB, for 2026-11-29), and `grids.json` for the map. The table's `rank` is a dense rank by count within a layout, and `for_widths_mi` names the window widths an H3 layout is a comparator for. Outlines are densified (8 points per edge for squares 50 miles or wider) before they are taken back to latitude and longitude, so a 100-mile square keeps its true curved shape. The map shows the densest 4,000 cells of each layout rather than all of them, to keep the page near 4.5 MB; the outlined cells are the 10 most distinct by the same 25% overlap rule as the comparison. H3 neighbourhoods are in the table but not on the map, because 7-cell disks at the same resolution overlap and read as noise.

## Not yet done

Synthetic cluster injection, maintained top-k rankings, persistence (DuckDB or BigQuery storage of counters), MiniBatch `partial_fit` under the stream, repeated controlled timings on documented hardware, and replay of real changes once a second snapshot is loaded.
