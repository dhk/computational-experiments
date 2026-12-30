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
  select s,
         regexp_full_match(s, '[0-9]+(-[0-9]+){0,2}') as is_ndc,
         regexp_replace(s, '[^0-9]', '', 'g') as d,
         string_split(s, '-') as seg
  from i
), l as (
  select *,
         case len(seg) when 3 then length(seg[1]) || '-' || length(seg[2]) || '-' || length(seg[3])
                       when 2 then length(seg[1]) || '-' || length(seg[2]) end as w
  from p
)
select sp.ndc11, sp.ndc11_hyphenated, sp.ndc_as_delivered, sp.ndc_layout,
       sp.proprietary_name, sp.nonproprietary_name, sp.labeler_name, sp.directory_status,
       sp.ndc11_hyphenated || ' · ' || coalesce(sp.proprietary_name, sp.nonproprietary_name, '') as choice,
       count(*) over () as n_matches,
       case
         when not l.is_ndc then 'name search'
         when l.w = '6-4-2' or (len(l.seg) = 1 and length(l.d) = 12) then '12-digit (6-4-2) NDC'
         when len(l.seg) = 3 then 'hyphenated package NDC, padded to 5-4-2'
         when len(l.seg) = 2 then 'product NDC: every package of the product'
         when length(l.d) = 11 then '11-digit NDC'
         when length(l.d) = 10 then '10-digit NDC without hyphens: ambiguous, matched as FDA delivered it'
         else 'short number, padded to 11 digits'
       end as matched_as
from ndc.search_package sp, l
where l.s <> ''
  and (
    (l.is_ndc and l.w in ('4-4-2', '5-3-2', '5-4-1', '5-4-2')
       and sp.ndc11 = lpad(l.seg[1], 5, '0') || lpad(l.seg[2], 4, '0') || lpad(l.seg[3], 2, '0'))
    or (l.is_ndc and (l.w = '6-4-2' or (len(l.seg) = 1 and length(l.d) = 12)) and sp.ndc12 = l.d)
    or (l.is_ndc and l.w in ('4-4', '5-3', '5-4')
       and sp.ndc_product11 = lpad(l.seg[1], 5, '0') || lpad(l.seg[2], 4, '0'))
    or (l.is_ndc and len(l.seg) = 1 and length(l.d) = 11 and sp.ndc11 = l.d)
    or (l.is_ndc and len(l.seg) = 1 and length(l.d) = 10 and sp.delivered_digits = l.d)
    or (l.is_ndc and len(l.seg) = 1 and length(l.d) between 1 and 9 and sp.ndc11 = lpad(l.d, 11, '0'))
    or (not l.is_ndc and (sp.proprietary_name ilike '%' || l.s || '%' or sp.nonproprietary_name ilike '%' || l.s || '%'))
  )
order by sp.ndc11
limit 200
```

{#if matches.length === 0 && String(inputs.ndc ?? '').trim() !== ''}

No package matches. A 10-digit NDC without hyphens can't be converted safely; if it doesn't match FDA's own spelling, add the hyphens.

{:else if matches.length > 0}

<Value data={matches} column=matched_as/>: <Value data={matches} column=n_matches/> match(es).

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
-- Counted from drill_step directly: a query built on the steps query fails while the package pick is unset.
select count(*) as n
from ndc.drill_step d, (select ndc11, ndc_product11 from ndc.search_package where ndc11 = '${inputs.pick.value}') p
where d.step_order = 6
  and ((d.key_type = 'package' and d.key = p.ndc11) or (d.key_type = 'product' and d.key = p.ndc_product11))
```

{#if hcpcs_count.length > 0 && hcpcs_count[0].n === 0}

No HCPCS code: CMS's crosswalk doesn't map this package to a Part B billing code (CPT codes are withheld under the AMA licence).

{/if}

{/if}
