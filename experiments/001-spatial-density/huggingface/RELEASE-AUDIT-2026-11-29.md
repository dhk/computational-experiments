# FCC wireless dataset release audit and PR handoff

Hugging Face dataset: `davehk/fcc-wireless-towers-and-links`. Tag `snapshot-2026-11-29` and `main` resolved to the same commit, `522c359cc41ded5df6e3120a1d4b1dcbd581b16f`. The audit covered 10 Parquet files, 10,334,564 rows, and 900 sampled rows. Nine configs loaded in both standard and streaming mode. All file row counts matched the card.

Intended use is public analysis and agent queries. Keep the release moving after fixing broken loading, invalid geometry, and the card's misleading claims. The handling of personal names is a courtesy for people represented in public FCC records. The existing name-blanking rule passed. Keep public FRNs, call signs, site addresses, and FCC record links. Review likely contact strings privately and remove confirmed incidental contact details. Avoid broader redaction work as a release dependency.

## PR 1 — Make every advertised config load

- `fact_registration_change.parquet` has zero rows and a zero-row Parquet group. Standard and streaming loading fail with Arrow's “BatchSize must be greater than 0” error.
- In `stage_gold.py`, omit the empty file and config from the staged release. Document that change history becomes available when two comparable snapshots produce change rows.
- Acceptance: test both an empty and a nonempty change table. Every generated config loads through `datasets.load_dataset`, and the README inventory matches the staged files and row counts.

## PR 2 — Validate coordinate bounds before matching and calculating geometry

- `uls_bridge_structure_location` and `uls_fact_antenna_snapshot` each contain 1 latitude outside ±90° and 4 longitudes outside ±180°. These counts can refer to the same source locations. `uls_fact_microwave_path` has 1 out-of-range receiver longitude with populated length and bearing.
- Apply bounds checks in the gold transformation before matching or calculating distance, length, or bearing. Preserve the source row. Set invalid coordinates and dependent calculations to null, with an explicit indication of invalid source coordinates wherever useful.
- Acceptance: no out-of-range or nonfinite coordinates in the staged files. A fixture with an invalid endpoint produces no derived geometry from that endpoint. Valid endpoints and existing nullable link semantics still work.

## PR 3 — Make the dataset card accurate

- The current introduction implies that licensed antennas and paths are on registered structures. The bridge includes 2,911,515 locations with no ASR number and 24,151 that cite an ASR number without a match. Describe the release as records from the listed FCC archives, with ASR links where available.
- Explain that this release has one populated observation date, 2026-11-29, with historical attributes and no ASR change rows. State the intended public analysis and agent-query uses, the nominal nature of filed antenna geometry, and that the `train` split label is a loader convention. Show a revision-pinned loading example.
- Clarify that site addresses are included. The audit found email-shaped values in 4 `dim_owner.entity_name` rows and 2 `dim_structure.structure_street_address` rows, plus phone-shaped candidates in those columns and `uls_dim_licence.licensee_name`. Confirm the candidates privately before changing those records. Avoid including example values in PRs or logs.
- Explain name blanking and permit link-back to the original FCC record. The full scan found zero names on 391,474 Individual or missing-type ASR owner rows and on 85,784 equivalent ULS licence rows. Keep the existing CC BY 4.0 statement for the derived tables and the FCC credit.
- Acceptance: the rendered card describes what the release contains, its coverage, retained identifiers, source links, and how to query it. Each example runs against the pinned release.

## PR 4 — Investigate and document ULS value anomalies

- `uls_fact_antenna_snapshot.azimuth`: 130,587 values equal to 360°, 29,929 above 360°, including 29,839 equal to 999. `uls_fact_microwave_path.bearing_deg`: 65 values equal to 360°. Normalize 360° to 0° where equivalent. Validate the meaning of 999 against FCC definitions before treating it as a sentinel.
- Antenna frequencies: 132 zero minima, 125 zero maxima, 29 rows with minimum above maximum. Confirm source semantics and flag invalid ranges.
- Height screening flagged 1,299 `height_to_tip` and 1,379 `height_to_center_raat` values outside the provisional 0–1,000 band. Confirm units and valid negative or sentinel values before modifying the data.
- Licence dates: 3 grant dates after the snapshot, 260 expiration dates before grant, and 305 cancellations before grant. Check FCC lifecycle semantics and flag anomalies that survive that review.
- Acceptance: document tested units, ranges and sentinel meanings. Add regression fixtures for verified cases and distinguish retained source anomalies from normalized values.

## PR 5 — Pin provenance and improve reproducibility

- Capture the exact FCC archive inventory, download timestamps, archive hashes, transform commit, per-file hashes and row counts, and table date ranges in a release manifest. The stager currently uses the maximum snapshot date from two tables, which does not establish common build lineage.
- Pin the gold dictionaries to the release. All 184 shipped column names were present in the linked dictionaries. Add precise row grain, expected join cardinality, null semantics, and units where unclear, plus a citation for this release.
- The joins tested had zero non-null orphans and zero fan-out. There were 4 missing ASR owner keys, 2 missing antenna licence keys, and 14 antenna rows without a bridge match on `(snapshot_date, unique_system_identifier, location_number)`. Document these optional relationships and use left joins in examples.
- Keep config names stable across snapshots. Add `tabular` to the discoverability tags and consider making `dim_structure` the default preview. Benchmark smaller row groups for `dim_owner` only if query or download performance warrants it.
- Acceptance: the release manifest maps every shipped file and schema to a reproducible build, and card links resolve to documentation for that version.

## Hub checks after publication

The private viewer returned `501 NotSupportedPrivateRepositoryError`, and Croissant was unavailable. After publication, verify previews for all advertised configs and compare Croissant fields and record sets to the Parquet schema. The earlier audit found only the expected staged files and initial `.gitattributes` in the two reachable commit inventories.

References: [Hugging Face config syntax](https://huggingface.co/docs/hub/datasets-manual-configuration), [dataset cards](https://huggingface.co/docs/hub/datasets-cards), [revision-pinned loading](https://huggingface.co/docs/datasets/loading), [viewer access](https://huggingface.co/docs/dataset-viewer/quick_start), and [Croissant metadata](https://huggingface.co/docs/dataset-viewer/croissant).
