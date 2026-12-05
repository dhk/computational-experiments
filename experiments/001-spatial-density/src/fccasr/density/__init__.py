"""Experiment 001 density methods: the reference overlapping windows and their comparators.

The definitions follow the research specification (Open Research Ledger #3):

- ``windows``: square windows of width 100, 10 and 3 miles laid on a lattice
  with half-width stride, so each point belongs to four windows per scale and
  twelve overall; plus non-overlapping grids at the same widths.
- ``h3cells``: native H3 cell counts and H3 neighbourhood (k=1 disk) sums.
- ``clusters``: full K-means and MiniBatch K-means.
- ``evaluate``: the common fixed-area objective every method is scored on.

These modules need the ``density`` extra: ``uv sync --extra density``.
"""
