# FCC BigQuery release audit and PR handoff

Audited live project `computational-experiments` in US and repository commit `2b493fe68946e5f02bdc4889fbecba7dad6709a0` on December 6, 2026. Inspected all six legacy and renamed FCC dataset inventories, all 15 current gold object definitions, and selected bronze and silver metadata. Ran capped aggregate SELECTs against current gold and the silver reject tables. Counts are live BigQuery counts unless stated otherwise. No BigQuery objects, permissions, or data were changed.

## P0 — Set retention on the copied partitions

The renamed datasets have no table expiration default. Even so, `fcc_wireless.fact_registration_snapshot`, `fact_registration_change`, `uls_bridge_structure_location`, `uls_fact_antenna_snapshot`, and `uls_fact_microwave_path` have `timePartitioning.expirationMs=5184000000`. Selected silver and bronze partitions have the same value. BigQuery computes expiration from the UTC partition boundary. The 2026-11-29 partitions therefore reach expiration on **2027-01-28 UTC**. Deletion of fact partitions can leave dimensions available and the map empty.

Inventory `TABLE_OPTIONS` across all three current datasets. For tables intended to retain history, clear the live setting with `ALTER TABLE ... SET OPTIONS (partition_expiration_days=NULL)` and encode the intended retention in deployment checks. Set a deliberate bronze retention policy separately. Verify the November partition and the effective options after deployment. [Google partition expiration guidance](https://cloud.google.com/bigquery/docs/managing-partitioned-tables#set_the_partition_expiration)

## P1 — Fix coordinates and antenna angles once upstream

The full live gold aggregate matched Hugging Face for the fields tested:
- 3,817,482 antennas, with 1 latitude outside range and 4 longitudes outside range. 130,587 azimuths equal 360°, 29,929 exceed 360°, and 29,839 of those equal 999.
- 690,797 microwave paths, with 1 invalid receiver longitude that still has derived geometry and 65 bearings equal to 360°.
- Antenna frequencies: 132 zero minima, 125 zero maxima, and 29 reversed ranges. Licence dates: 3 grants after the snapshot, 260 expirations before grant, 305 cancellations before grant. Assess FCC field semantics before rejecting legacy date or height values.

In [ULS silver](https://github.com/dhk/computational-experiments/blob/2b493fe68946e5f02bdc4889fbecba7dad6709a0/experiments/001-spatial-density/src/fccasr/uls/silver.py#L150-L205), coordinate and direction checks log rejects without preventing those values from reaching gold. Implement shared normalization before the [gold calculations](https://github.com/dhk/computational-experiments/blob/2b493fe68946e5f02bdc4889fbecba7dad6709a0/experiments/001-spatial-density/src/fccasr/uls/gold.py#L48-L61). Preserve the source row and reject evidence, null unusable endpoints and dependent geometry, verify FCC sentinel semantics before normalizing 999, and represent north consistently. Rebuild both destinations from the same validated artifact set. Acceptance: invalid endpoints never produce length or bearing, and both environments agree on aggregate counts for the rebuilt snapshot.

## P1 — Make BigQuery Geography views defensive

The current gold views reference the new dataset. `v_beam_wedge` still admits **8,971 active latest-snapshot rows with azimuth >360°** under its current input predicate. No out-of-range coordinates reached that predicate or the current active path predicate in this snapshot. The risk remains in the SQL: `ST_GEOGPOINT` throws on invalid latitude and wraps invalid longitude, and an outer `SAFE.ST_MAKEPOLYGON` does not protect argument evaluation. The path view checks endpoint latitude presence only.

In [render/views.py](https://github.com/dhk/computational-experiments/blob/2b493fe68946e5f02bdc4889fbecba7dad6709a0/experiments/001-spatial-density/src/fccasr/render/views.py#L41-L111), guard all geography constructors with explicit finite coordinate bounds, require all path endpoint components, and accept only usable directions before arc generation. Validate that a malformed fixture cannot fail an entire map query or silently wrap into a false location. Confirm valid north-facing wedges still render. [Google Geography function semantics](https://cloud.google.com/bigquery/docs/reference/standard-sql/geography_functions#st_geogpoint)

## P1 — Prevent a partial or stale BigQuery publish

[ASR loads](https://github.com/dhk/computational-experiments/blob/2b493fe68946e5f02bdc4889fbecba7dad6709a0/experiments/001-spatial-density/src/fccasr/bigquery.py#L242-L277) and [ULS loads](https://github.com/dhk/computational-experiments/blob/2b493fe68946e5f02bdc4889fbecba7dad6709a0/experiments/001-spatial-density/src/fccasr/uls/bigquery.py#L175-L201) silently skip missing local files. Full-table replacement and description restoration are separate jobs. ULS bronze replaces a partition with the first family file, then appends the other family files in separate jobs. Each load job is atomic individually. A later failure can leave a partial bronze partition, mixed public release state, or a table with missing descriptions.

Preflight the expected inputs, selected FCC families, and snapshot manifest before executing any load. For ULS bronze, load each complete partition in one job from a combined local Parquet or a complete staged URI set. For public data, stage and validate the full manifest before promoting, retain the prior release for recovery, and expose a release marker only after the complete publication succeeds. Check schema, descriptions, partition options, row counts, and dataset access after publishing. Acceptance: a missing file fails before any live write and a simulated later failure leaves the last complete public release discoverable. [Google load job atomicity](https://cloud.google.com/bigquery/docs/loading-data-cloud-storage-parquet)

## P2 — Make the rename verification catch drift

The [rename script](https://github.com/dhk/computational-experiments/blob/2b493fe68946e5f02bdc4889fbecba7dad6709a0/experiments/001-spatial-density/bigquery/migrations/2026-12-06-rename-datasets.py#L46-L124) force-copies tables from legacy names and checks row count, object type, number of described fields, and existence of same-named views. This misses partition expiration, field type or description changes with equal counts, view definitions and dependencies, and access policy. Both the old and current gold and silver datasets still grant `allAuthenticatedUsers` read access. The old names can still be discovered, and a force-copy rerun could overwrite newer destination data.

Compare normalized schemas, partition and clustering settings, view definition and references, and intended access. Make copying into a populated target opt-in and show the impacted objects before execution. Mark legacy datasets superseded and identify remaining consumers before any access change or retirement. The current bronze datasets showed no direct public grant in dataset metadata. Project-level effective access was outside this check.

## P2 — Improve discovery and public diagnostics

The ten gold base tables all have field descriptions. `exp001_grid_cells` has 12 undocumented fields and the logical view schemas expose no field descriptions. Add a concise consumer catalog with grain, keys, units, snapshot, and query examples, especially for the map surfaces. An empty `fact_registration_change` is valid in BigQuery. Keep its stable schema and document the expected zero rows while there is one snapshot. The config suppression from the Hugging Face handoff applies to the Hub loader.

The public silver reject tables exposed 12 ASR and 32,211 ULS diagnostic rows with a `raw_value` field. The aggregate scan found zero email-shaped values. The raw payload still has no general guarantee when a source record is malformed. Keep useful public diagnostics and make reason, column and counts the public interface if future rejects can contain incidental contact text. Gold name blanking passed on both audited live dimensions. Preserve public FRNs, call signs, site addresses and FCC links under the owner’s release decision.

## Scope of parity evidence

Current gold base-table metadata row counts match the ten Hub files. The selected full-column aggregates match for the ULS and name-blanking checks reported here. Whole-row equality across platforms, end-to-end view rendering, and public query access from a second identity were outside this audit. Keep a shared release manifest with source archive hashes and table fingerprints to make future parity checks repeatable. Treat BigQuery retention, promotion, view validation and legacy cutover as separate implementation work from Hub config loading and viewer metadata.
