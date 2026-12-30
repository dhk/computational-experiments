-- Case 5: Medicaid spend by state for one quarter, with suppressed states marked, not zero.
-- BigQuery Standard SQL. Set the quarter in the WHERE clause.
SELECT state,
       CASE WHEN COUNTIF(NOT suppressed) = 0 THEN 'suppressed'
            WHEN COUNTIF(suppressed) > 0 THEN 'partly suppressed'
            ELSE 'reported' END AS status,
       IF(COUNTIF(NOT suppressed) > 0, SUM(total_amount_reimbursed), NULL) AS spend,
       COUNT(*) AS source_rows,
       COUNTIF(suppressed) AS suppressed_rows
FROM `computational-experiments.ndc.fact_medicaid_utilisation`
WHERE NOT is_national_total
  AND quarter_start_date = (SELECT MAX(quarter_start_date) FROM `computational-experiments.ndc.fact_medicaid_utilisation`)
GROUP BY state
ORDER BY spend DESC
