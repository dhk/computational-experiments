# Data

Nothing under this directory is committed except this README and `.gitignore`.

```text
data/
  raw/<snapshot_date>/            the five NIC CSV zips, saved by hand, and manifest.json
  bronze/<table>/<date>.parquet   attributes, relationships, transformations: every column as text, with lineage
  silver/<table>/<date>.parquet   entity, relationship, transformation, rejects
  silver/entity_history_scd2.parquet   entity history (cumulative)
  gold/*.parquet                  star schema, rebuilt on every run
  reports/<date>.json             row counts, parse statistics, the source manifest
```

`manifest.json` records each file's name, size, modification time and SHA-256. A build refuses a file that changed after it was registered. Results must cite the manifest of the snapshot they used.
