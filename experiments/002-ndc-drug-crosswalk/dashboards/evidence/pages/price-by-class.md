---
title: Price over time by class
---

NADAC per unit for the packages in one FDA Established Pharmacologic Class, brand against generic. NADAC is a pharmacy's average acquisition cost per pricing unit (each, mL or gram), not what a payer or patient pays.

```sql classes
select class_name, count(distinct ndc11) as packages
from ndc.price_point
group by class_name
order by packages desc, class_name
```

<Dropdown name=cls data={classes} value=class_name title="Class (FDA EPC)"/>

```sql weekly
-- NADAC rows are change points. Each week takes every package's latest price on or before that
-- Monday (an as-of join), then the median across packages.
with p as (
  select * from ndc.price_point where class_name = '${inputs.cls.value}'
), w as (
  select unnest(generate_series(
    -- From the first Monday of 2023 (PRICE_FROM in ndcx.dashboards); earlier rows are seeds.
    greatest(date '2023-01-02', (select date_trunc('week', min(effective_date)) from p)::date),
    -- Through the week after the newest rate in the release, so a rate that took effect after
    -- Monday still shows, and a class whose rates are all older is carried forward.
    ((select max(effective_date) from ndc.price_point) + interval 6 day)::date,
    interval 7 day))::date as week
), k as (
  select distinct ndc11 from p
), wk as (
  select w.week, k.ndc11 from w cross join k
)
-- The series comes from the matched rate, so a package that changes classification or pricing
-- unit is counted once a week, in the series its rate held that week.
select wk.week, x.brand_generic || ' (' || x.pricing_unit || ')' as series,
       median(x.nadac_per_unit) as median_per_unit, count(*) as packages
from wk
asof join p x on x.ndc11 = wk.ndc11 and wk.week >= x.effective_date
group by all
order by wk.week, series
```

```sql steps
select effective_date, ndc11, ndc_description, brand_generic, pricing_unit,
       previous_per_unit, nadac_per_unit, pct_change
from ndc.price_point
where class_name = '${inputs.cls.value}' and is_step
order by effective_date desc, abs(pct_change) desc
```

<LineChart data={weekly} x=week y=median_per_unit series=series yFmt='$0.0000' title="Median NADAC per unit, weekly" step=true>
  <ReferenceLine x='2024-12-01' label="Dec 2024: generic rates move to a 3-month moving average"/>
</LineChart>

A series mixes strengths and package sizes, so its level means less than its shape. Units never mix: each series is one pricing unit.

### Step changes

Price moves of 25% or more between one NADAC rate and the next, for this class.

<DataTable data={steps} rows=20 search=true>
  <Column id=effective_date title="Effective"/>
  <Column id=ndc11 title="NDC"/>
  <Column id=ndc_description title="Description"/>
  <Column id=brand_generic title="Brand or generic"/>
  <Column id=previous_per_unit title="Before" fmt='$0.0000'/>
  <Column id=nadac_per_unit title="After" fmt='$0.0000'/>
  <Column id=pct_change title="Change" fmt=pct0 contentType=delta/>
</DataTable>

<Details title="How class membership is joined">

Each package is placed in the class its product holds today. The class bridge is Type 2 history, but its dates are when the pipeline saw a change in a weekly snapshot (since December 2026). An as-of join on those dates would drop every price before the first snapshot, so this page uses current membership and says so.

</Details>
