---
title: Medicaid map
---

Medicaid units and spend by state for one class and quarter, from CMS's State Drug Utilization Data. CMS suppresses counts under 11. A state whose every row is suppressed has no number here, and is not zero. A partly suppressed state's totals are lower bounds.

```sql classes
select class_name, sum(spend) as spend
from ndc.medicaid_state
group by class_name
order by spend desc nulls last, class_name
```

```sql quarters
select distinct year_quarter from ndc.medicaid_state order by year_quarter desc
```

<Dropdown name=cls data={classes} value=class_name title="Class (FDA EPC)"/>
<Dropdown name=qtr data={quarters} value=year_quarter title="Quarter"/>

```sql states
select state, status, units, spend, source_rows, suppressed_rows,
       case when status = 'suppressed' then 'suppressed by CMS'
            else '$' || format('{:,.0f}', spend) || case when status = 'partly suppressed' then ' or more' else '' end
       end as spend_shown
from ndc.medicaid_state
where class_name = '${inputs.cls.value}' and year_quarter = '${inputs.qtr.value}'
order by spend desc nulls last, state
```

```sql reported
select * from ${states} where status <> 'suppressed'
```

```sql counts
select count(*) filter (where status = 'reported') as reported,
       count(*) filter (where status = 'partly suppressed') as partly,
       count(*) filter (where status = 'suppressed') as suppressed
from ${states}
```

<BigValue data={counts} value=reported title="States reported"/>
<BigValue data={counts} value=partly title="Partly suppressed"/>
<BigValue data={counts} value=suppressed title="Fully suppressed"/>

<AreaMap data={states} areaCol=state geoJsonUrl='/dashboards/us-states.json' basemap='/dashboards/blank-tile.png' geoId=abbrev value=status legendType=categorical title="Reporting status" startingLat=39 startingLong=-96 startingZoom=3 tooltip={[{id: 'state', showColumnName: false, valueClass: 'font-bold'}, {id: 'status'}, {id: 'spend_shown', title: 'Spend'}]}/>

<AreaMap data={reported} areaCol=state geoJsonUrl='/dashboards/us-states.json' basemap='/dashboards/blank-tile.png' geoId=abbrev value=spend valueFmt=usd0 title="Spend where reported (suppressed states left blank)" startingLat=39 startingLong=-96 startingZoom=3 tooltip={[{id: 'state', showColumnName: false, valueClass: 'font-bold'}, {id: 'spend_shown', title: 'Spend'}, {id: 'status'}]}/>

<DataTable data={states} rows=all search=true>
  <Column id=state title="State"/>
  <Column id=status title="Status"/>
  <Column id=spend_shown title="Spend"/>
  <Column id=units title="Units" fmt=num0/>
  <Column id=source_rows title="Rows"/>
  <Column id=suppressed_rows title="Suppressed rows"/>
</DataTable>

<Details title="Why not Evidence's USMap">

Evidence's simpler `USMap` component turns a missing value into 0 in its tooltip, so a suppressed state would read as zero spend. These maps use `AreaMap` with a status layer instead.

The maps have no background tiles. Evidence's default tile server (Carto) now needs an API key and stamps "API KEY REQUIRED" over the map without one, and the state outlines carry the picture on their own.

</Details>
