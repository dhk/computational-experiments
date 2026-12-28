---
title: Data quality
---

What the government files don't agree on, shown as data rather than hidden.

```sql orphan_summary
select source, count(*) as ndcs
from ndc.orphan_ndc
group by source
order by ndcs desc
```

```sql orphans
select * from ndc.orphan_ndc
```

```sql rx
select * from ndc.orphan_rxcui
```

```sql rx_summary
select tty, count(*) as concepts from ndc.orphan_rxcui group by tty order by concepts desc
```

## NDCs that CMS knows and FDA doesn't

Package NDCs in a CMS file (NADAC, Medicaid utilisation, the ASP crosswalk or the Medicaid rebate list) that no version of the FDA NDC Directory or NSDE in this dataset lists. Common causes: a package discontinued before the first snapshot, a repackager's code, or a typing error in the source.

<BarChart data={orphan_summary} x=source y=ndcs swapXY=true title="Unknown NDCs by CMS source"/>

<DataTable data={orphans} rows=20 search=true>
  <Column id=source title="Source"/>
  <Column id=ndc11 title="NDC (11-digit)"/>
  <Column id=source_name title="Name or code in the source"/>
  <Column id=first_date title="First seen"/>
  <Column id=last_date title="Last seen"/>
</DataTable>

## RxNorm drugs with no current package

Prescribable RxNorm drug concepts (clinical and branded drugs and packs) that no current NDC maps to.

<BarChart data={rx_summary} x=tty y=concepts title="By RxNorm term type"/>

<DataTable data={rx} rows=20 search=true>
  <Column id=rxcui title="RxCUI"/>
  <Column id=tty title="Type"/>
  <Column id=name title="Name"/>
</DataTable>

## CPT codes withheld

CPT codes are licensed by the AMA, so silver and gold never carry them. The count withheld per quarter is in BigQuery's `computational-experiments.ndc_silver.rejects` (reason `cpt_withheld`), not in the Hugging Face files these pages are built from.
