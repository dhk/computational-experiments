-- Case 6: rejects per snapshot and reason, including CPT codes withheld (counted, never shown).
-- BigQuery Standard SQL. ndc_silver.rejects is in BigQuery only, not in the Hugging Face files.
SELECT snapshot_date, source_table, reason, COUNT(*) AS rejected
FROM `computational-experiments.ndc_silver.rejects`
GROUP BY snapshot_date, source_table, reason
ORDER BY snapshot_date DESC, rejected DESC;
