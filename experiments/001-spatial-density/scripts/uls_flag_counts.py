"""Per-flag counts for issues #61 and #69 on a built ULS gold layer (latest snapshot).

Usage, from this experiment folder: uv run python scripts/uls_flag_counts.py <data folder>
Read-only; prints tables. The last two tables list the most common out-of-band heights,
to see whether any single value looks like a code (for example 9999).
"""
import sys
import duckdb
D = sys.argv[1]
G, S = f"{D}/uls/gold", f"{D}/uls/silver"
snap = duckdb.sql(f"select max(snapshot_date) from read_parquet('{G}/uls_fact_antenna_snapshot.parquet')").fetchone()[0]
print("snapshot", snap)
q = lambda s: print(duckdb.sql(s))
q(f"""select 'bridge' t, coordinate_status, count(*) n from read_parquet('{G}/uls_bridge_structure_location.parquet')
      where snapshot_date = '{snap}' group by all
      union all select 'antenna', coordinate_status, count(*) from read_parquet('{G}/uls_fact_antenna_snapshot.parquet')
      where snapshot_date = '{snap}' group by all
      union all select 'path transmit', transmit_coordinate_status, count(*) from read_parquet('{G}/uls_fact_microwave_path.parquet')
      where snapshot_date = '{snap}' group by all
      union all select 'path receiver', receiver_coordinate_status, count(*) from read_parquet('{G}/uls_fact_microwave_path.parquet')
      where snapshot_date = '{snap}' group by all order by 1, 2""")
q(f"""select count(*) as coordinate_rejects from read_parquet('{S}/uls_rejects/{snap}/data.parquet')
      where reason = 'coordinate out of range'""")
q(f"""select count(*) filter (where latitude is not null and not (isfinite(latitude) and abs(latitude) <= 90)) bad_lat,
             count(*) filter (where longitude is not null and not (isfinite(longitude) and abs(longitude) <= 180)) bad_lon,
             count(*) filter (where coordinate_status <> 'valid' and latitude is not null) not_nulled
      from read_parquet('{G}/uls_fact_antenna_snapshot.parquet')""")
q(f"""select count(*) filter (where (transmit_coordinate_status <> 'valid' or receiver_coordinate_status <> 'valid')
                               and (length_km is not null or bearing_deg is not null)) geometry_left
      from read_parquet('{G}/uls_fact_microwave_path.parquet')""")
q(f"""select 'antenna' t, frequency_range_valid, height_suspect, count(*) n
      from read_parquet('{G}/uls_fact_antenna_snapshot.parquet') where snapshot_date = '{snap}' group by all order by 2, 3""")
q(f"""select count(*) filter (where frequency_min_mhz = 0) zero_min, count(*) filter (where frequency_max_mhz = 0) zero_max,
             count(*) filter (where frequency_min_mhz > frequency_max_mhz) min_above_max,
             count(*) filter (where height_to_tip < 0 or height_to_tip > 1000) tip_out,
             count(*) filter (where height_to_center_raat < 0 or height_to_center_raat > 1000) raat_outside_0_1000,
             count(*) filter (where height_to_center_raat < -1000 or height_to_center_raat > 6194) raat_flagged
      from read_parquet('{G}/uls_fact_antenna_snapshot.parquet') where snapshot_date = '{snap}'""")
q(f"""select licence_dates_inconsistent, count(*) n, count(*) filter (where is_current) current_versions
      from read_parquet('{G}/uls_dim_licence.parquet') group by all order by 1""")
q(f"""select count(*) filter (where grant_date > valid_from) grant_after_snapshot,
             count(*) filter (where expired_date < grant_date) expired_before_grant,
             count(*) filter (where cancellation_date < grant_date) cancelled_before_grant
      from read_parquet('{G}/uls_dim_licence.parquet') where is_current""")
for c, lo, hi in (("height_to_tip", 0, 1000), ("height_to_center_raat", -1000, 6194)):
    q(f"""select {c}, count(*) n from read_parquet('{G}/uls_fact_antenna_snapshot.parquet')
          where snapshot_date = '{snap}' and ({c} < {lo} or {c} > {hi}) group by 1 order by 2 desc limit 10""")
