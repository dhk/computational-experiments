-- Case 3: Part B payment limit against NADAC, per package, with and without the unit conversion.
-- BigQuery Standard SQL. Same logic as ndcx.dashboards.TABLES["partb_vs_nadac"].
WITH q AS (
  SELECT MAX(quarter_start_date) AS d FROM `computational-experiments.ndc.fact_asp_payment_limit`
), asp AS (
  SELECT a.hcpcs_code, a.payment_limit, a.effective_quarter
  FROM `computational-experiments.ndc.fact_asp_payment_limit` a JOIN q ON a.quarter_start_date = q.d
), nadac AS (
  SELECT n.ndc11, n.nadac_per_unit, n.pricing_unit
  FROM `computational-experiments.ndc.fact_nadac_price` n CROSS JOIN q
  WHERE n.effective_date <= DATE_ADD(q.d, INTERVAL 3 MONTH)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY n.ndc11 ORDER BY n.effective_date DESC, n.as_of_date DESC) = 1
), rebate AS (
  SELECT ndc11, units_per_pkg_size, unit_type,
         CASE WHEN unit_type IN ('EA', 'TAB', 'CAP', 'SUP', 'TDP') THEN 'EA'
              WHEN unit_type IN ('ML', 'GM') THEN unit_type END AS nadac_unit
  FROM `computational-experiments.ndc.dim_medicaid_rebate` WHERE is_current
)
SELECT b.ndc11, b.hcpcs_code, b.hcpcs_dosage, asp.effective_quarter, asp.payment_limit,
       nadac.nadac_per_unit, nadac.pricing_unit,
       SAFE_DIVIDE(asp.payment_limit, nadac.nadac_per_unit) AS naive_ratio,
       IF(r.nadac_unit = nadac.pricing_unit,
          SAFE_DIVIDE(asp.payment_limit * b.bill_units_per_pkg, nadac.nadac_per_unit * r.units_per_pkg_size),
          NULL) AS converted_ratio
FROM `computational-experiments.ndc.bridge_ndc_hcpcs` b
JOIN asp ON asp.hcpcs_code = b.hcpcs_code
JOIN nadac ON nadac.ndc11 = b.ndc11
LEFT JOIN rebate r ON r.ndc11 = b.ndc11
WHERE b.is_current
ORDER BY b.hcpcs_code, b.ndc11
