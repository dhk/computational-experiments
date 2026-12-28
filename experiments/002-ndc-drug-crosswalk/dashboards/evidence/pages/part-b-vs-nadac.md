---
title: Part B versus pharmacy price
---

Medicare Part B's payment limit (ASP) is per HCPCS billing unit, say 10 mg. NADAC is per NDC pricing unit: each, mL or gram. Dividing one by the other directly compares different amounts of drug. This page sets the naive ratio beside a per-package comparison that converts both sides.

```sql pb
select * from ndc.partb_vs_nadac
```

```sql summary
select conversion, count(*) as packages
from ndc.partb_vs_nadac
group by conversion
order by packages desc
```

```sql converted
select median(naive_ratio) as median_naive, median(converted_ratio) as median_converted,
       count(*) as packages,
       count(*) filter (where (naive_ratio > 1) <> (converted_ratio > 1)) as flipped
from ndc.partb_vs_nadac
where conversion = 'converted'
```

<BigValue data={converted} value=packages title="Packages converted"/>
<BigValue data={converted} value=median_naive title="Median naive ratio" fmt='0.00"x"'/>
<BigValue data={converted} value=median_converted title="Median per-package ratio" fmt='0.00"x"'/>
<BigValue data={converted} value=flipped title="Packages where the naive ratio points the wrong way"/>

A ratio above 1 means Part B pays more than pharmacies' average cost for the same package. "Points the wrong way" counts packages where the naive ratio says the opposite of the converted one.

<BarChart data={summary} x=conversion y=packages swapXY=true title="Which packages can be converted"/>

A package converts only when CMS's Medicaid rebate file gives its units per package in the same unit NADAC prices it in. Otherwise it stays unconverted rather than guessed.

<DataTable data={pb} rows=20 search=true>
  <Column id=ndc11_hyphenated title="NDC"/>
  <Column id=proprietary_name title="Product"/>
  <Column id=hcpcs_code title="HCPCS"/>
  <Column id=hcpcs_dosage title="Billing unit"/>
  <Column id=payment_limit title="Part B per billing unit" fmt='$0.000'/>
  <Column id=nadac_per_unit title="NADAC per unit" fmt='$0.0000'/>
  <Column id=pricing_unit title="NADAC unit"/>
  <Column id=naive_ratio title="Naive ratio" fmt='0.00'/>
  <Column id=partb_per_package title="Part B per package" fmt='$0.00'/>
  <Column id=nadac_per_package title="NADAC per package" fmt='$0.00'/>
  <Column id=converted_ratio title="Per-package ratio" fmt='0.00'/>
  <Column id=conversion title="Conversion"/>
</DataTable>

Part B: the newest quarter of CMS's ASP payment limits, <Value data={pb} column=effective_quarter/>. NADAC: each package's latest rate up to that quarter's end.
