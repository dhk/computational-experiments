---
title: Drill-down from a package
---

Type an NDC in any format: hyphenated 10-digit (4-4-2, 5-3-2 or 5-4-1), 11-digit billing format with or without hyphens, FDA's 12-digit format, a product NDC (labeler-product), or part of a drug name.

```sql examples
select p.ndc_as_delivered, p.ndc11, p.proprietary_name
from ndc.search_package p
where p.ndc11 in (select key from ndc.drill_step where step_order = 6)
  and p.ndc_layout <> '5-4-2'
order by p.ndc11
limit 3
```

{#if examples.length > 0}

Examples with a Part B code: <Value data={examples} column=ndc_as_delivered row=0/>, <Value data={examples} column=ndc_as_delivered row=1/> or <Value data={examples} column=ndc11 row=2/> (the last in 11-digit form).

{/if}

<TextInput name=ndc title="NDC or drug name" placeholder="e.g. 0002-1433-80 or 00002143380"/>

```sql matches
-- Before anything is typed the input renders as 'undefined'; treat that as empty.
with i as (
  select case when trim('${inputs.ndc}') = 'undefined' then '' else trim('${inputs.ndc}') end as s
), p as (
  select s, regexp_replace(s, '[^0-9]', '', 'g') as d, string_split(s, '-') as seg from i
)
select sp.ndc11, sp.ndc11_hyphenated, sp.ndc_as_delivered, sp.ndc_layout,
       sp.proprietary_name, sp.nonproprietary_name, sp.labeler_name, sp.directory_status,
       sp.ndc11_hyphenated || ' · ' || coalesce(sp.proprietary_name, sp.nonproprietary_name, '') as choice,
       case
         when len(p.seg) = 3 then 'hyphenated package NDC, padded to 5-4-2'
         when length(p.d) = 12 then '12-digit (6-4-2) NDC'
         when len(p.seg) = 2 then 'product NDC: every package of the product'
         when length(p.d) = 11 then '11-digit NDC'
         when length(p.d) = 10 then '10-digit NDC without hyphens: ambiguous, matched as FDA delivered it'
         when p.d <> '' then 'short number, padded to 11 digits'
         else 'name search'
       end as matched_as
from ndc.search_package sp, p
where p.s <> ''
  and (
    (len(p.seg) = 3 and sp.ndc11 = lpad(p.seg[1], 5, '0') || lpad(p.seg[2], 4, '0') || lpad(p.seg[3], 2, '0'))
    or (length(p.d) = 12 and len(p.seg) in (1, 3) and sp.ndc12 = p.d)
    or (len(p.seg) = 2 and sp.ndc_product11 = lpad(p.seg[1], 5, '0') || lpad(p.seg[2], 4, '0'))
    or (len(p.seg) = 1 and length(p.d) = 11 and p.d = p.s and sp.ndc11 = p.d)
    or (len(p.seg) = 1 and length(p.d) = 10 and p.d = p.s and sp.delivered_digits = p.d)
    or (len(p.seg) = 1 and length(p.d) between 1 and 9 and p.d = p.s and sp.ndc11 = lpad(p.d, 11, '0'))
    or (p.d = '' and (sp.proprietary_name ilike '%' || p.s || '%' or sp.nonproprietary_name ilike '%' || p.s || '%'))
  )
order by sp.ndc11
limit 200
```

{#if matches.length === 0 && String(inputs.ndc ?? '').trim() !== ''}

No package matches. A 10-digit NDC without hyphens can't be converted safely; if it doesn't match FDA's own spelling, add the hyphens.

{:else if matches.length > 0}

<Value data={matches} column=matched_as/>: <Value data={matches} column=ndc11 agg=count/> match(es).

<Dropdown name=pick data={matches} value=ndc11 label=choice title="Package"/>

```sql pkg
select * from ndc.search_package where ndc11 = '${inputs.pick.value}'
```

```sql steps
select d.step_order, d.step, d.code, d.label, d.detail
from ndc.drill_step d, (select ndc11, ndc_product11 from ndc.search_package where ndc11 = '${inputs.pick.value}') p
where (d.key_type = 'package' and d.key = p.ndc11)
   or (d.key_type = 'product' and d.key = p.ndc_product11)
order by d.step_order, d.label
```

### Package <Value data={pkg} column=ndc11_hyphenated/>

<Value data={pkg} column=package_description/>. As FDA delivered it: <Value data={pkg} column=ndc_as_delivered/> (<Value data={pkg} column=ndc_layout/>); 11-digit <Value data={pkg} column=ndc11/>; 12-digit <Value data={pkg} column=ndc12/>. Directory status: <Value data={pkg} column=directory_status/>.

### Product <Value data={pkg} column=ndc_product11/>

<Value data={pkg} column=proprietary_name/> (<Value data={pkg} column=nonproprietary_name/>), <Value data={pkg} column=dosage_form/>, <Value data={pkg} column=route_names/>. <Value data={pkg} column=marketing_category/> from <Value data={pkg} column=labeler_name/>.

### Substances, classes, RxNorm and Part B

<DataTable data={steps} rows=all groupBy=step groupsOpen=true>
  <Column id=step title="Step"/>
  <Column id=code title="Code"/>
  <Column id=label title="Name"/>
  <Column id=detail title="Detail"/>
</DataTable>

```sql hcpcs_count
select count(*) as n from ${steps} where step_order = 6
```

{#if hcpcs_count.length > 0 && hcpcs_count[0].n === 0}

No HCPCS code: CMS's crosswalk doesn't map this package to a Part B billing code (CPT codes are withheld under the AMA licence).

{/if}

{/if}
