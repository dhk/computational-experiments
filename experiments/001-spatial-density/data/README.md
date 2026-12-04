# Data

Nothing under this directory is committed except this README, `.gitignore` and `suppressions.csv`.

```text
data/
  raw/<snapshot_date>/        r_tower.zip, a_tower.zip, d_tower.zip, manifest.json
  bronze/<table>/<date>/      every FCC record type and field, as text, with lineage
  silver/<table>/<date>/      typed tables, registration, rejects
  silver/*_history_scd2.parquet   ownership and status history (cumulative)
  gold/*.parquet              star schema, rebuilt on every run
  reports/<date>.json         row counts, parse statistics, the source manifest
```

`manifest.json` records each zip's URL, retrieval time, HTTP Last-Modified, size and SHA-256. Results must cite the manifest of the snapshot they used.

## Suppressions

`suppressions.csv` lists identifiers to remove from every layer, for corrections and takedown requests (design note, section 6). Columns: `key` (`unique_system_identifier`, `registration_number` or `faa_study_number`) and `value`. After adding a line, run `python -m fccasr rebuild` and reload every snapshot so the rows also leave BigQuery, including history. Record why in the pull request, not in this file.
