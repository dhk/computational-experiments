"""Slim tables for the six dashboard test cases (design note 001, section 9).

``dashboards-prep`` reads the published gold Parquet files (a Hugging Face revision or a local
gold folder) and writes one small Parquet file per dashboard table. The dashboards in
``dashboards/evidence`` read only these files: a static site ships its data to the browser, so
each table carries just what its page shows.

Nothing here writes to the data folder or publishes anything.
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb

# Hugging Face release the dashboards are built from. Pinned, so a rebuild shows the same data.
HF_REPO = "davehk/ndc-drug-crosswalk"
HF_TAG = "snapshot-2026-12-22"
HF_BASE = f"https://huggingface.co/datasets/{HF_REPO}/resolve/{HF_TAG}/data"

# Gold tables the prep reads.
GOLD = ("ndc_wide", "dim_package", "dim_product", "dim_labeler", "dim_rxnorm_concept", "dim_hcpcs",
        "dim_medicaid_rebate", "bridge_product_substance", "bridge_product_pharm_class",
        "bridge_ndc_ingredient", "bridge_ndc_rxcui", "bridge_ndc_hcpcs", "fact_asp_payment_limit",
        "fact_nadac_price", "fact_package_change", "fact_medicaid_utilisation")

# NADAC history shown from this date, early enough to show the December 2024 change to a
# three-month moving average for generic rates (design note, section 4).
PRICE_FROM = "2023-01-01"
# A price move at least this large (either way) is marked as a step change.
STEP = 0.25

# NADAC prices EA, ML or GM. The Medicaid rebate file's unit types map to those three; any other
# unit type has no safe conversion and stays unconverted.
REBATE_UNIT_TO_NADAC = {"EA": "EA", "TAB": "EA", "CAP": "EA", "SUP": "EA", "TDP": "EA",
                        "ML": "ML", "GM": "GM"}

# Each output table: (name, SQL over views named after the gold tables).
TABLES: dict[str, str] = {
    # Case 1: one row per package, with every format a user might type.
    "search_package": """
select ndc11, ndc11_hyphenated, ndc_as_delivered,
       replace(ndc_as_delivered, '-', '') as delivered_digits,
       ndc12, ndc_layout, ndc_product11, proprietary_name, nonproprietary_name, dosage_form,
       route_names, marketing_category, labeler_name, directory_status, package_description,
       nadac_per_unit, nadac_pricing_unit, nadac_effective_date
from ndc_wide
order by ndc11""",
    # Case 1: the drill-down path, one row per step. key_type says whether key is a package
    # (ndc11) or a product (ndc_product11); the page selects both for the chosen package.
    "drill_step": """
with latest_asp as (
  select hcpcs_code, payment_limit, effective_quarter,
         row_number() over (partition by hcpcs_code order by quarter_start_date desc) as rn
  from fact_asp_payment_limit
)
select 'product' as key_type, ndc_product11 as key, 2 as step_order, 'Substance' as step,
       null as code, substance_name as label,
       trim(concat_ws(' ', cast(strength as varchar), strength_unit)) as detail
from bridge_product_substance where is_current
union all
select 'product', ndc_product11, 3, 'Class (' || class_type || ')', null, class_name, null
from bridge_product_pharm_class where is_current
union all
select 'package', ndc11, 4, 'Ingredient (RxNorm ' || ingredient_tty || ')', ingredient_rxcui,
       ingredient_name, null
from bridge_ndc_ingredient
union all
select 'package', b.ndc11, 5, 'RxNorm concept (' || coalesce(c.tty, '?') || ')', b.rxcui, c.name, null
from bridge_ndc_rxcui b
left join dim_rxnorm_concept c on c.rxcui = b.rxcui and c.is_current
where b.is_current
union all
select 'package', b.ndc11, 6, 'HCPCS (Part B)', b.hcpcs_code, h.short_description,
       case when a.payment_limit is null then 'no payment limit in the files'
            else 'payment limit $' || cast(round(a.payment_limit, 4) as varchar) || ' per '
                 || coalesce(b.hcpcs_dosage, 'billing unit') || ' (' || a.effective_quarter || ')' end
from bridge_ndc_hcpcs b
left join dim_hcpcs h on h.hcpcs_code = b.hcpcs_code and h.is_current
left join latest_asp a on a.hcpcs_code = b.hcpcs_code and a.rn = 1
where b.is_current
order by key, step_order, label""",
    # Case 2: NADAC change points for packages in an FDA Established Pharmacologic Class.
    # Class membership is the current one: SCD2 dates are when the pipeline saw a change (weekly
    # snapshots since December 2026), so an as-of join would drop every earlier price.
    "price_point": f"""
with epc as (
  select distinct ndc_product11, class_name
  from bridge_product_pharm_class
  where is_current and class_type = 'EPC'
), p as (
  select n.ndc11, n.effective_date, n.nadac_per_unit, n.pricing_unit,
         case when n.classification_for_rate_setting like 'B%' then 'Brand' else 'Generic' end as brand_generic,
         n.ndc_description
  from fact_nadac_price n
  where n.nadac_per_unit is not null
  qualify row_number() over (partition by n.ndc11, n.effective_date order by n.as_of_date desc nulls last) = 1
), seeded as (
  -- Keep each package's last rate before the window as a seed, so the as-of join has a price
  -- from the window's first week and the first in-window change has something to compare with.
  select *, max(effective_date) filter (where effective_date < date '{PRICE_FROM}')
              over (partition by ndc11) as seed_date
  from p
), s as (
  select *, lag(nadac_per_unit) over w as previous_per_unit, lag(pricing_unit) over w as previous_unit
  from seeded
  where effective_date >= date '{PRICE_FROM}' or effective_date = seed_date
  window w as (partition by ndc11 order by effective_date)
)
-- A change of pricing unit (EA to ML, say) is not a price change: no percentage, no step.
select e.class_name, s.ndc11, s.ndc_description, s.brand_generic, s.pricing_unit, s.effective_date,
       s.nadac_per_unit, s.previous_per_unit, s.previous_unit,
       case when s.previous_per_unit > 0 and s.previous_unit = s.pricing_unit
            then s.nadac_per_unit / s.previous_per_unit - 1 end as pct_change,
       coalesce(s.previous_unit = s.pricing_unit
                and abs(s.nadac_per_unit / nullif(s.previous_per_unit, 0) - 1) >= {STEP}, false) as is_step
from s
join epc e on e.ndc_product11 = left(s.ndc11, 9)
order by e.class_name, s.ndc11, s.effective_date""",
    # Case 3: Part B payment limit against NADAC for crosswalked packages, per package, with and
    # without the unit conversion. NADAC per package needs NDC units per package, taken from the
    # Medicaid rebate file only when its unit type matches NADAC's pricing unit.
    "partb_vs_nadac": f"""
with q as (select max(quarter_start_date) as d from fact_asp_payment_limit),
asp as (
  select a.hcpcs_code, a.payment_limit, a.effective_quarter, a.quarter_start_date
  from fact_asp_payment_limit a join q on a.quarter_start_date = q.d
), nadac as (
  select n.ndc11, n.nadac_per_unit, n.pricing_unit, n.effective_date
  from fact_nadac_price n, q
  where n.effective_date < q.d + interval 3 month  -- the quarter's own rates, not the next quarter's first day
  qualify row_number() over (partition by n.ndc11 order by n.effective_date desc, n.as_of_date desc nulls last) = 1
), rebate as (
  select ndc11, units_per_pkg_size,
         case unit_type {" ".join(f"when '{k}' then '{v}'" for k, v in REBATE_UNIT_TO_NADAC.items())} end as nadac_unit,
         unit_type
  from dim_medicaid_rebate where is_current
)
-- A row is converted only when every number the conversion needs is there and positive;
-- otherwise it says why, and its converted figures stay null.
, joined as (
  select b.ndc11, w.ndc11_hyphenated, w.proprietary_name, w.nonproprietary_name, b.hcpcs_code,
         b.hcpcs_dosage, b.bill_units_per_pkg, asp.effective_quarter, asp.payment_limit,
         nadac.nadac_per_unit, nadac.pricing_unit, nadac.effective_date as nadac_effective_date,
         r.units_per_pkg_size, r.unit_type as rebate_unit_type,
         case when r.ndc11 is null then 'no Medicaid rebate row'
              when r.nadac_unit is null then 'rebate unit ' || r.unit_type || ' has no NADAC equivalent'
              when r.nadac_unit <> nadac.pricing_unit then 'units differ: rebate ' || r.unit_type || ', NADAC ' || nadac.pricing_unit
              when coalesce(asp.payment_limit, 0) <= 0 then 'no positive Part B payment limit'
              when coalesce(r.units_per_pkg_size, 0) <= 0 then 'no usable package size'
              when coalesce(b.bill_units_per_pkg, 0) <= 0 then 'no billing units per package'
              when coalesce(nadac.nadac_per_unit, 0) <= 0 then 'no positive NADAC rate'
              else 'converted' end as conversion
  from bridge_ndc_hcpcs b
  join asp on asp.hcpcs_code = b.hcpcs_code
  join nadac on nadac.ndc11 = b.ndc11
  left join rebate r on r.ndc11 = b.ndc11
  left join ndc_wide w on w.ndc11 = b.ndc11
  where b.is_current
)
select *,
       payment_limit / nullif(nadac_per_unit, 0) as naive_ratio,
       case when conversion = 'converted' then payment_limit * bill_units_per_pkg end as partb_per_package,
       case when conversion = 'converted' then nadac_per_unit * units_per_pkg_size end as nadac_per_package,
       case when conversion = 'converted'
            then (payment_limit * bill_units_per_pkg) / (nadac_per_unit * units_per_pkg_size) end as converted_ratio
from joined
order by hcpcs_code, ndc11""",
    # Case 4: change events per snapshot, by type and marketing category.
    "churn_event": """
select c.change_date, c.change_type,
       case when c.ndc11 is not null then 'package' when c.ndc_product11 is not null then 'product'
            else 'labeler' end as level,
       coalesce(p.marketing_category, '(none)') as marketing_category,
       coalesce(l.labeler_name, c.from_value, '(unknown)') as labeler_name,
       count(*) as events
from fact_package_change c
left join dim_product p on p.ndc_product11 = coalesce(c.ndc_product11, left(c.ndc11, 9)) and p.is_current
left join dim_labeler l on l.labeler_code = coalesce(c.labeler_code, left(c.ndc11, 5), left(c.ndc_product11, 5))
                       and l.is_current
group by all
order by c.change_date, c.change_type, events desc""",
    # Case 4: labeler renames, old and new names side by side.
    "labeler_rename": """
select change_date, labeler_code, from_value as old_name, to_value as new_name
from fact_package_change
where change_type = 'labeler_renamed'
order by change_date, labeler_code""",
    # Case 5: Medicaid utilisation by state, quarter and EPC class. A cell is suppressed when every
    # row in it is; its sums are then null, never zero. A partly suppressed cell's sums are lower bounds.
    "medicaid_state": """
with epc as (
  select distinct ndc_product11, class_name
  from bridge_product_pharm_class where is_current and class_type = 'EPC'
)
select e.class_name, u.state, u.year, u.quarter,
       cast(u.year as varchar) || '-Q' || cast(u.quarter as varchar) as year_quarter,
       count(*) as source_rows,
       count(*) filter (where u.suppressed) as suppressed_rows,
       case when count(*) filter (where not u.suppressed) = 0 then 'suppressed'
            when count(*) filter (where u.suppressed) > 0 then 'partly suppressed'
            else 'reported' end as status,
       case when count(*) filter (where not u.suppressed) > 0 then sum(u.units_reimbursed) end as units,
       case when count(*) filter (where not u.suppressed) > 0 then sum(u.total_amount_reimbursed) end as spend
from fact_medicaid_utilisation u
join epc e on e.ndc_product11 = left(u.ndc11, 9)
where not u.is_national_total
group by all
order by e.class_name, u.year, u.quarter, u.state""",
    # Case 6: NDCs in CMS files that no FDA package version knows.
    "orphan_ndc": """
with known as (select distinct ndc11 from dim_package),
refs as (
  select 'NADAC' as source, ndc11, any_value(ndc_description) as source_name,
         min(effective_date) as first_date, max(effective_date) as last_date
  from fact_nadac_price group by ndc11
  union all
  select 'Medicaid utilisation', ndc11, any_value(product_name), min(quarter_start_date), max(quarter_start_date)
  from fact_medicaid_utilisation where ndc11 is not null group by ndc11
  union all
  select 'ASP NDC-HCPCS crosswalk', ndc11, any_value(hcpcs_code), min(valid_from), max(coalesce(valid_to, valid_from))
  from bridge_ndc_hcpcs group by ndc11
  union all
  select 'Medicaid rebate list', ndc11, any_value(fda_product_name), min(valid_from), max(coalesce(valid_to, valid_from))
  from dim_medicaid_rebate group by ndc11
)
select r.* from refs r
where r.ndc11 not in (select ndc11 from known)
order by r.source, r.ndc11""",
    # Case 6: prescribable RxNorm drug concepts with no current package.
    "orphan_rxcui": """
select c.rxcui, c.tty, c.name
from dim_rxnorm_concept c
where c.is_current and c.tty in ('SCD', 'SBD', 'GPCK', 'BPCK')
  and c.rxcui not in (select rxcui from bridge_ndc_rxcui where is_current)
order by c.tty, c.name""",
}


def _source_path(source: str, table: str) -> str:
    base = source.rstrip("/")
    return f"{base}/{table}.parquet"


def prep(source: str, out: Path, tables: tuple[str, ...] | None = None) -> dict:
    """Write each dashboard table to ``out/<name>.parquet``; return row counts and the source.

    ``source`` is a folder or an https base URL holding ``<gold table>.parquet`` files.
    """
    out.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    if source.startswith(("http://", "https://")):
        con.sql("install httpfs; load httpfs")
    for t in GOLD:
        path = _source_path(source, t).replace("'", "''")
        con.sql(f"create view {t} as select * from read_parquet('{path}')")
    counts = {}
    for name in tables or tuple(TABLES):
        target = (out / f"{name}.parquet").as_posix().replace("'", "''")
        con.sql(f"copy ({TABLES[name]}) to '{target}' (format parquet, compression zstd)")
        counts[name] = con.sql(f"select count(*) from read_parquet('{target}')").fetchone()[0]
    manifest = {"source": source, "tables": counts,
                "bytes": {n: (out / f"{n}.parquet").stat().st_size for n in counts}}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest
