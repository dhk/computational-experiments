---
title: Market churn
---

What changed in the FDA NDC Directory between weekly snapshots: new and discontinued packages, exclusions, relabels and labeler renames. The pipeline has recorded weekly snapshots since December 2026, so this shows weeks, not months.

```sql by_week
select change_date, change_type, sum(events) as events
from ndc.churn_event
group by all
order by change_date, change_type
```

```sql types
select change_type, sum(events) as events
from ndc.churn_event
group by change_type
order by events desc
```

<BarChart data={by_week} x=change_date y=events series=change_type type=stacked title="Changes per weekly snapshot"/>

<Dropdown name=ctype data={types} value=change_type title="Change type"/>

```sql by_category
select marketing_category, sum(events) as events
from ndc.churn_event
where change_type = '${inputs.ctype.value}'
group by marketing_category
order by events desc
```

```sql by_labeler
select labeler_name, sum(events) as events
from ndc.churn_event
where change_type = '${inputs.ctype.value}'
group by labeler_name
order by events desc
limit 20
```

<BarChart data={by_category} x=marketing_category y=events swapXY=true title="By marketing category"/>

<DataTable data={by_labeler} rows=20 title="Top labelers">
  <Column id=labeler_name title="Labeler (current name)"/>
  <Column id=events title="Changes"/>
</DataTable>

### Labeler renames

```sql renames
select * from ndc.labeler_rename order by change_date desc
```

Labeler names are Type 2 history. A dashboard that groups by name splits one labeler in two across a rename; the tables above use each labeler's current name.

<DataTable data={renames} rows=20 search=true>
  <Column id=change_date title="Seen"/>
  <Column id=labeler_code title="Labeler code"/>
  <Column id=old_name title="Old name"/>
  <Column id=new_name title="New name"/>
</DataTable>
