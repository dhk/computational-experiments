"""Gold: the star schema, rebuilt whole from silver on every run (design note, section 8).

Dimensions carry SCD2 validity from the silver histories; bridges link
products and packages to substances, classes, RxNorm concepts and HCPCS codes
with their own validity, RxNorm ingredients to MeSH conditions (VA MED-RT) and
those conditions to MeSH descriptors (NLM MeSH, current state only), and
packages to their RxNorm ingredients (current state only), and conditions to ICD-10-CM codes (CDC NCHS) through
the DOID and Mondo disease ontologies; facts are per package per snapshot, per change, per
price and per state-quarter of Medicaid use. ``ndc_wide`` flattens the current
state for dashboard tools that do not join well.

Every validity date is an observation date: the snapshot in which the change
was seen. The sources' own business dates (marketing start and end, NADAC
effective dates, CMS quarters) are attributes.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

from .silver import HISTORIES, history_path

log = logging.getLogger("ndcx")

GOLD_TABLES = (
    "dim_date", "dim_labeler", "dim_product", "dim_package", "dim_substance", "dim_pharm_class",
    "dim_rxnorm_concept", "dim_hcpcs", "dim_medicaid_rebate",
    "bridge_product_substance", "bridge_product_pharm_class", "bridge_ndc_rxcui", "bridge_ndc_hcpcs",
    "fact_package_snapshot", "fact_package_change", "fact_nadac_price", "fact_asp_payment_limit",
    "fact_medicaid_utilisation", "ndc_wide",
    "dim_condition", "bridge_ingredient_condition", "bridge_ndc_ingredient", "bridge_condition_descriptor",
    "dim_icd10cm", "bridge_condition_icd10cm",
    "dim_snapshot", "fact_source_load", "fact_medicaid_load",
)

# The SDUD columns whose values make a quarter's content hash: a refresh is a load whose hash differs.
SDUD_CONTENT = ("ndc11", "utilization_type", "state", "is_national_total", "suppressed", "product_name",
                "units_reimbursed", "number_of_prescriptions", "total_amount_reimbursed",
                "medicaid_amount_reimbursed", "non_medicaid_amount_reimbursed")

# RxNorm term types ranked from pack down to ingredient. bridge_ndc_ingredient walks RxNorm
# relationships only towards a lower rank, so a path can never climb from a component to another
# drug that shares it and on to that drug's other ingredients. Relationships are taken in either
# direction because the rank, not RxNorm's direction convention, decides which way is down.
TTY_RANK = {"BPCK": 6, "GPCK": 6, "SBD": 5, "SCD": 4, "SBDG": 4, "SBDF": 4, "SBDC": 3,
            "SCDG": 2, "SCDF": 2, "SCDC": 2, "MIN": 1, "PIN": 1, "IN": 0}
INGREDIENT_TTYS = ("IN", "PIN", "MIN")
WALK_RELAS = ("has_ingredient", "ingredient_of", "has_ingredients", "ingredients_of", "has_precise_ingredient",
              "precise_ingredient_of", "tradename_of", "has_tradename", "consists_of", "constitutes",
              "contains", "contained_in", "has_part", "part_of")
# Each hop goes to a strictly lower rank, so no walk is longer than the number of ranks (6).
WALK_MAX_HOPS = 6

# Empty stand-ins, so gold builds before every source has been seen once.
_EMPTY = {
    "nadac": "select null::varchar as ndc11, null::date as effective_date, null::decimal(18,5) as nadac_per_unit, "
             "null::varchar as pricing_unit, null::varchar as pharmacy_type_indicator, null::boolean as otc, "
             "null::varchar as explanation_code, null::varchar as classification_for_rate_setting, "
             "null::date as as_of_date, null::date as snapshot_date, null::varchar as ndc_description where false",
    "asp_payment_limit": "select null::varchar as hcpcs_code, null::varchar as effective_quarter, "
                         "null::varchar as short_description, null::varchar as hcpcs_code_dosage, "
                         "null::decimal(18,3) as payment_limit, null::date as snapshot_date where false",
    "sdud": "select null::varchar as ndc11, null::varchar as utilization_type, null::varchar as state, "
            "null::boolean as is_national_total, null::int as year, null::int as quarter, "
            "null::date as quarter_start_date, null::boolean as suppressed, null::varchar as product_name, "
            "null::double as units_reimbursed, null::bigint as number_of_prescriptions, "
            "null::decimal(18,2) as total_amount_reimbursed, null::decimal(18,2) as medicaid_amount_reimbursed, "
            "null::decimal(18,2) as non_medicaid_amount_reimbursed, null::date as snapshot_date where false",
    "rxnorm_concept": "select null::varchar as rxcui, null::varchar as tty, null::varchar as name, "
                      "null::date as snapshot_date where false",
}
_EMPTY_RELATIONSHIP = ("select null::varchar as rxcui1, null::varchar as rela, null::varchar as rxcui2, "
                       "null::date as snapshot_date where false")


def _latest(silver_root: Path, table: str) -> Path | None:
    files = sorted((silver_root / table).glob("*/data.parquet")) if (silver_root / table).exists() else []
    return files[-1] if files else None


def _history_sql(name: str) -> str:
    spec = HISTORIES[name][0]
    cols = [spec.sk, *spec.key, *spec.attr_cols(), "attr_hash", "valid_from", "valid_to", "is_current",
            "history_source"]
    def typed(c: str) -> str:
        if c in ("valid_from", "valid_to"):
            return f"null::date as {c}"
        return f"null::{'boolean' if c.startswith('is_') else 'varchar'} as {c}"
    return "select " + ", ".join(typed(c) for c in cols) + " where false"


_EMPTY_LEDGER = ("select null::date as snapshot_date, null::varchar as family, null::varchar as file, "
                 "null::varchar as sha256, null::bigint as bytes, null::varchar as url, "
                 "null::varchar as retrieved_at, null::varchar as last_modified where false")


def build_gold(silver_root: Path, gold_root: Path, ledger_root: Path | None = None) -> dict:
    """Build every gold table. ``ledger_root`` holds one Parquet file per built snapshot (pipeline.write_ledger);
    it defaults to ``ledger`` beside the silver folder."""
    silver_root, gold_root = Path(silver_root), Path(gold_root)
    ledger_root = Path(ledger_root) if ledger_root else silver_root.parent / "ledger"
    gold_root.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    ledger = sorted(ledger_root.glob("*.parquet")) if ledger_root.exists() else []
    con.sql("create view s_build_ledger as "
            + (f"select * from read_parquet({[str(f) for f in ledger]!r}, union_by_name = true)" if ledger
               else _EMPTY_LEDGER))

    # The MED-RT release each snapshot read, from its own silver partition (the version is carried in the
    # history, so an unchanged link keeps the release that opened it and can't say which release is current).
    medrt = sorted((silver_root / "medrt_indication").glob("*/data.parquet")) \
        if (silver_root / "medrt_indication").exists() else []
    con.sql("create view s_medrt_release as "
            + (f"select snapshot_date, max(medrt_version) as medrt_version "
               f"from read_parquet({[str(f) for f in medrt]!r}, union_by_name = true) group by snapshot_date"
               if medrt else "select null::date as snapshot_date, null::varchar as medrt_version where false"))

    for name in HISTORIES:
        p = history_path(silver_root, name)
        con.sql(f"create view h_{name} as " + (f"select * from read_parquet('{p}')" if p.exists()
                                                 else _history_sql(name)))
    for table in ("package_status", "nadac", "asp_payment_limit", "sdud", "rxnorm_concept", "product_route"):
        files = sorted((silver_root / table).glob("*/data.parquet")) if (silver_root / table).exists() else []
        if files:
            con.sql(f"create view s_{table} as select * from read_parquet({[str(f) for f in files]!r}, union_by_name = true)")
        elif table in _EMPTY:
            con.sql(f"create view s_{table} as {_EMPTY[table]}")
        else:
            con.sql(f"create view s_{table} as select null::varchar as ndc11, null::date as snapshot_date where false")

    # Every ICD-10-CM release read, for each code's first and last fiscal year.
    icd = sorted((silver_root / "icd10cm_code").glob("*/data.parquet")) \
        if (silver_root / "icd10cm_code").exists() else []
    con.sql("create view s_icd10cm_code_all as "
            + (f"select * from read_parquet({[str(f) for f in icd]!r}, union_by_name = true)" if icd
               else "select null::varchar as icd10cm_code, null::integer as fiscal_year, "
                    "null::date as snapshot_date where false"))

    rel = _latest(silver_root, "rxnorm_relationship")  # RxNorm is skipped in weeks it did not change
    con.sql("create view s_rxnorm_relationship as "
            + (f"select * from read_parquet('{rel}')" if rel else _EMPTY_RELATIONSHIP))
    con.sql("create temp table first_snapshot as select min(snapshot_date) as d from s_package_status")

    tables = {
        "dim_labeler": """
            select labeler_sk, labeler_code, labeler_name, valid_from, valid_to, is_current, history_source
            from h_labeler order by labeler_code, valid_from""",
        "dim_product": """
            select product_sk, ndc_product11, substr(ndc_product11, 1, 5) || '-' || substr(ndc_product11, 6) as ndc_product11_hyphenated,
                   * exclude (product_sk, ndc_product11, attr_hash)
            from h_product order by ndc_product11, valid_from""",
        "dim_package": """
            select package_sk, ndc11, substr(ndc11, 1, 5) || '-' || substr(ndc11, 6, 4) || '-' || substr(ndc11, 10) as ndc11_hyphenated,
                   * exclude (package_sk, ndc11, attr_hash)
            from h_package order by ndc11, valid_from""",
        "dim_substance": """
            select distinct md5(upper(substance_name)) as substance_sk, upper(substance_name) as substance_name
            from h_product_substance order by substance_name""",
        "dim_pharm_class": """
            select distinct md5(upper(class_name) || chr(31) || class_type) as pharm_class_sk,
                   class_name, class_type
            from h_product_class
            qualify row_number() over (partition by pharm_class_sk order by class_name) = 1
            order by class_type, class_name""",
        "dim_rxnorm_concept": """
            select rxnorm_concept_sk, rxcui, tty, name, valid_from, valid_to, is_current, history_source
            from h_rxnorm_concept order by rxcui, valid_from""",
        "dim_hcpcs": """
            select hcpcs_sk, hcpcs_code, short_description, hcpcs_code_dosage, effective_quarter,
                   valid_from, valid_to, is_current, history_source
            from h_hcpcs order by hcpcs_code, valid_from""",
        "dim_medicaid_rebate": """
            select mdrp_sk, ndc11, * exclude (mdrp_sk, ndc11, attr_hash)
            from h_mdrp order by ndc11, valid_from""",
        "bridge_product_substance": """
            select ndc_product11, md5(upper(substance_name)) as substance_sk, upper(substance_name) as substance_name,
                   ordinal, strength, strength_unit, valid_from, valid_to, is_current
            from h_product_substance order by ndc_product11, ordinal, valid_from""",
        "bridge_product_pharm_class": """
            select ndc_product11, md5(upper(class_name) || chr(31) || class_type) as pharm_class_sk,
                   class_name, class_type, valid_from, valid_to, is_current
            from h_product_class order by ndc_product11, class_type, class_name, valid_from""",
        "bridge_ndc_rxcui": """
            select ndc11, rxcui, valid_from, valid_to, is_current from h_ndc_rxcui order by ndc11, rxcui, valid_from""",
        "bridge_ndc_hcpcs": """
            select ndc11, hcpcs_code, effective_quarter, hcpcs_dosage, pkg_size, pkg_qty, bill_units,
                   bill_units_per_pkg, valid_from, valid_to, is_current
            from h_ndc_hcpcs order by ndc11, hcpcs_code, valid_from""",
        # Every MeSH descriptor a MED-RT condition rolls up to, in the current MeSH. MED-RT gives a
        # concept ID (M...), matched on the concept; a descriptor or supplementary record ID given
        # instead is matched on the record. A supplementary record can sit under several descriptors:
        # the primary one is the only one, or the only major heading, and otherwise there is none.
        "bridge_condition_descriptor": """
            with cond as (select distinct mesh_id from h_medrt_indication),
            m as (select * from h_mesh_concept_descriptor where is_current),
            hit as (
                select c.mesh_id, m.descriptor_id, m.descriptor_name, m.record_type, m.record_ui,
                       m.is_major_heading, m.mesh_year
                from cond c join m on m.mesh_id = c.mesh_id
                union all
                select c.mesh_id, m.descriptor_id, m.descriptor_name, m.record_type, m.record_ui,
                       m.is_major_heading, m.mesh_year
                from cond c join m on m.record_ui = c.mesh_id
            ),
            one as (
                select mesh_id, descriptor_id, any_value(descriptor_name) as descriptor_name,
                       any_value(record_type) as record_type, any_value(record_ui) as record_ui,
                       bool_or(is_major_heading) as is_major_heading, max(mesh_year) as mesh_year
                from hit group by mesh_id, descriptor_id
            )
            select mesh_id, descriptor_id, descriptor_name, record_type, record_ui, is_major_heading,
                   count(*) over (partition by mesh_id) = 1
                       or (is_major_heading and count_if(is_major_heading) over (partition by mesh_id) = 1)
                       as is_primary,
                   mesh_year
            from one order by mesh_id, descriptor_id""",
        "dim_condition": """
            with c as (
                select mesh_id, arg_max(condition_name, valid_from) as condition_name,
                       bool_or(is_current) as has_current_link
                from h_medrt_indication group by mesh_id
            ),
            d as (select mesh_id, count(*) as n, any_value(record_type) as record_type
                  from bridge_condition_descriptor group by mesh_id),
            p as (select * from bridge_condition_descriptor where is_primary)
            select c.mesh_id, c.condition_name, c.has_current_link, p.descriptor_id as mesh_descriptor_id,
                   p.descriptor_name as mesh_descriptor_name, d.record_type as mesh_record_type,
                   coalesce(d.n, 0) as mesh_descriptor_count
            from c left join d on d.mesh_id = c.mesh_id left join p on p.mesh_id = c.mesh_id
            order by c.mesh_id""",
        # ICD-10-CM chapters, blocks, categories, subcategories and codes: each code's latest version,
        # with the first and last fiscal year whose release listed it. is_current: in the newest release read.
        "dim_icd10cm": """
            with yrs as (select icd10cm_code, min(fiscal_year) as first_fiscal_year,
                                max(fiscal_year) as last_fiscal_year
                         from s_icd10cm_code_all group by icd10cm_code),
            newest as (select max(fiscal_year) as fy from s_icd10cm_code_all)
            select h.icd10cm_code, h.code_compact, h.description, h.short_description, h.level, h.is_billable,
                   h.parent_code, h.chapter_code, h.chapter_title, h.block_code, h.block_title, h.category_code,
                   y.first_fiscal_year, y.last_fiscal_year,
                   h.is_current and y.last_fiscal_year is not distinct from (select fy from newest) as in_newest_release
            from h_icd10cm_code h left join yrs y on y.icd10cm_code = h.icd10cm_code
            qualify row_number() over (partition by h.icd10cm_code order by h.valid_from desc) = 1
            order by h.icd10cm_code""",
        # MED-RT condition to ICD-10-CM through DOID and Mondo, every row each ontology gives, SCD Type 2.
        # condition_id is dim_condition's key (the MeSH ID MED-RT gives); row_hash is the history's hash of
        # the tracked attributes.
        "bridge_condition_icd10cm": """
            select mesh_id as condition_id, source, source_term_id, source_term_name, source_version,
                   matched_mesh_id, icd10cm_code, match_type, path_length, via_term_id, is_equivalent, agreement,
                   valid_from, valid_to, is_current, attr_hash as row_hash
            from h_condition_icd10cm
            order by condition_id, source, source_term_id, icd10cm_code, match_type, valid_from""",
        "bridge_ingredient_condition": """
            select i.rxcui, i.ingredient_name, i.relation, i.mesh_id, i.condition_name, i.medrt_version,
                   i.valid_from, i.valid_to, i.is_current, p.descriptor_id as mesh_descriptor_id
            from h_medrt_indication i
            left join bridge_condition_descriptor p on p.mesh_id = i.mesh_id and p.is_primary
            order by i.rxcui, i.relation, i.mesh_id, i.valid_from""",
        "fact_nadac_price": """
            select ndc11, effective_date, nadac_per_unit, pricing_unit, pharmacy_type_indicator, otc,
                   explanation_code, classification_for_rate_setting, as_of_date, ndc_description
            from s_nadac
            qualify row_number() over (partition by ndc11, effective_date
                                       order by as_of_date desc nulls last, snapshot_date desc) = 1
            order by ndc11, effective_date""",
        "fact_asp_payment_limit": """
            select hcpcs_code, effective_quarter,
                   make_date(cast(substr(effective_quarter, 1, 4) as int),
                             cast(substr(effective_quarter, 6, 1) as int) * 3 - 2, 1) as quarter_start_date,
                   payment_limit, hcpcs_code_dosage
            from s_asp_payment_limit
            qualify row_number() over (partition by hcpcs_code, effective_quarter order by snapshot_date desc) = 1
            order by hcpcs_code, effective_quarter""",
        # CMS revises past quarters in later files, so the latest snapshot's row wins.
        "fact_medicaid_utilisation": """
            select ndc11, state, is_national_total, year, quarter, quarter_start_date, utilization_type,
                   suppressed, units_reimbursed, number_of_prescriptions, total_amount_reimbursed,
                   medicaid_amount_reimbursed, non_medicaid_amount_reimbursed, product_name,
                   snapshot_date as source_snapshot_date
            from s_sdud
            qualify row_number() over (partition by ndc11, state, year, quarter, utilization_type
                                       order by snapshot_date desc) = 1
            order by ndc11, state, year, quarter, utilization_type""",
    }
    report = {}

    def materialise(name: str, sql: str) -> None:
        t0 = time.monotonic()
        t = con.sql(sql).to_arrow_table()
        pq.write_table(t, gold_root / f"{name}.parquet", compression="zstd")
        con.register(name, t)
        report[name] = t.num_rows
        log.info("gold %s: %s rows in %.0fs", name, f"{t.num_rows:,}", time.monotonic() - t0)

    for name, sql in tables.items():
        materialise(name, sql)

    materialise("dim_date", """
        with bounds as (
            select min(d) as lo, max(d) as hi from (
                select snapshot_date as d from s_package_status
                union all select effective_date from fact_nadac_price
                union all select quarter_start_date from fact_asp_payment_limit
                union all select quarter_start_date from fact_medicaid_utilisation)
        )
        select cast(d as date) as date_day, year(d) as year, quarter(d) as quarter, month(d) as month,
               isodow(d) as iso_day_of_week, cast(year(d) as varchar) || 'Q' || cast(quarter(d) as varchar) as year_quarter
        from bounds, range(cast(lo as timestamp), cast(hi as timestamp) + interval 1 day, interval 1 day) t(d)
        order by 1""")

    # One row per package per snapshot, with the as-of keys and the NADAC price in effect.
    # The open-ended valid_to is coalesced, not tested with OR: an OR in the join condition
    # stops DuckDB using a hash join and it falls back to a nested loop (minutes on real data).
    materialise("fact_package_snapshot", """
        with s as (select * from s_package_status),
        pkg as (
            select s.snapshot_date, s.ndc11, s.ndc_product11, s.directory_status, d.package_sk
            from s left join dim_package d on d.ndc11 = s.ndc11 and d.valid_from <= s.snapshot_date
                 and s.snapshot_date < coalesce(d.valid_to, date '9999-12-31')
        ),
        prod as (
            select pkg.*, p.product_sk, p.labeler_code
            from pkg left join dim_product p on p.ndc_product11 = pkg.ndc_product11
                 and p.valid_from <= pkg.snapshot_date and pkg.snapshot_date < coalesce(p.valid_to, date '9999-12-31')
        ),
        lab as (
            select prod.*, l.labeler_sk
            from prod left join dim_labeler l on l.labeler_code = prod.labeler_code
                 and l.valid_from <= prod.snapshot_date and prod.snapshot_date < coalesce(l.valid_to, date '9999-12-31')
        )
        select lab.snapshot_date, lab.ndc11, lab.package_sk, lab.product_sk, lab.labeler_sk, lab.directory_status,
               n.nadac_per_unit, n.pricing_unit as nadac_pricing_unit, n.effective_date as nadac_effective_date
        from lab asof left join fact_nadac_price n on n.ndc11 = lab.ndc11 and n.effective_date <= lab.snapshot_date
        order by lab.snapshot_date, lab.ndc11""")

    materialise("fact_package_change", """
        with fs as (select d from first_snapshot),
        p as (
            select *, lag(directory_status) over w as prev_status, lag(valid_to) over w as prev_to,
                   lead(valid_from) over w as next_from, row_number() over w as n
            from h_package where history_source = 'observed'
            window w as (partition by ndc11 order by valid_from)
        ),
        pkg_events as (
            select valid_from as change_date, ndc11, ndc_product11, null::varchar as labeler_code,
                   case when n = 1 then 'new'
                        when prev_to < valid_from then 'reappeared'
                        when directory_status = prev_status then 'package_changed'
                        when directory_status = 'listed' then 'reactivated'
                        when directory_status like 'excluded_%' then 'excluded'
                        when directory_status = 'absent' then 'discontinued'
                        else 'status_changed' end as change_type,
                   case when n > 1 then prev_status end as from_value, directory_status as to_value
            from p, fs where valid_from > fs.d
            union all
            select valid_to, ndc11, ndc_product11, null, 'removed', directory_status, null
            from p where valid_to is not null and (next_from is null or next_from > valid_to)
        ),
        lb as (
            select *, lag(labeler_name) over (partition by labeler_code order by valid_from) as prev_name,
                   lag(valid_to) over (partition by labeler_code order by valid_from) as prev_to
            from h_labeler where history_source = 'observed'
        ),
        renames as (
            select valid_from, null, null, labeler_code, 'labeler_renamed', prev_name, labeler_name
            from lb where prev_name is not null and prev_to = valid_from
        ),
        membership as (
            select valid_from, null, ndc_product11, null, 'class_added', null, class_name
            from h_product_class, fs where valid_from > fs.d
            union all
            select valid_to, null, ndc_product11, null, 'class_removed', class_name, null
            from h_product_class where valid_to is not null
            union all
            select valid_from, ndc11, null, null, 'rxcui_added', null, rxcui from h_ndc_rxcui, fs where valid_from > fs.d
            union all
            select valid_to, ndc11, null, null, 'rxcui_removed', rxcui, null from h_ndc_rxcui where valid_to is not null
        )
        select * from pkg_events
        union all select * from renames
        union all select * from membership
        order by change_date, change_type, ndc11, ndc_product11, labeler_code""")

    rank = " ".join(f"when '{t}' then {r}" for t, r in TTY_RANK.items())
    relas = ", ".join(f"'{r}'" for r in WALK_RELAS)
    ingredients = ", ".join(f"'{t}'" for t in INGREDIENT_TTYS)
    # The walk runs as a loop of plain joins, one hop at a time. A recursive CTE gave the
    # same rows on made-up data but spilled more than 37 GB of temp files on real RxNorm
    # (82k concepts, 63k edges, under 43k rows per hop), so DuckDB's plan for it was the problem.
    con.sql(f"""create temp table walk_concept as
        select rxcui, tty, name, case tty {rank} end as tty_rank from dim_rxnorm_concept where is_current""")
    con.sql(f"""create temp table walk_edge as
        select distinct a.rxcui as src, b.rxcui as dst
        from (select rxcui1 as x, rxcui2 as y from s_rxnorm_relationship where rela in ({relas})
              union select rxcui2, rxcui1 from s_rxnorm_relationship where rela in ({relas})) r
        join walk_concept a on a.rxcui = r.x join walk_concept b on b.rxcui = r.y
        where b.tty_rank < a.tty_rank and a.tty not in ({ingredients})""")
    # Walk from each distinct RxCUI, not each package: many packages share an RxCUI.
    con.sql("""create temp table walk_frontier as
        select distinct rxcui as start, rxcui as node from bridge_ndc_rxcui where is_current""")
    con.sql("create temp table walk_seen as select start, node, 0 as hops from walk_frontier")
    for hop in range(1, WALK_MAX_HOPS + 1):
        con.sql("""create or replace temp table walk_frontier as
            select distinct f.start, e.dst as node from walk_frontier f join walk_edge e on e.src = f.node""")
        if not con.sql("select count(*) from walk_frontier").fetchone()[0]:
            break
        con.sql(f"insert into walk_seen select start, node, {hop} from walk_frontier")
    materialise("bridge_ndc_ingredient", f"""
        with reach as (
            select w.start, w.node, min(w.hops) as hops
            from walk_seen w join walk_concept c on c.rxcui = w.node and c.tty in ({ingredients})
            group by w.start, w.node
        ),
        rel_snapshot as (select max(snapshot_date) as d from s_rxnorm_relationship)
        select b.ndc11, r.node as ingredient_rxcui, c.tty as ingredient_tty, c.name as ingredient_name,
               min(r.hops) as hops, any_value(rs.d) as rxnorm_relationship_snapshot
        from bridge_ndc_rxcui b join reach r on r.start = b.rxcui
             join walk_concept c on c.rxcui = r.node, rel_snapshot rs
        where b.is_current
        group by b.ndc11, r.node, c.tty, c.name order by b.ndc11, ingredient_rxcui""")

    materialise("ndc_wide", """
        with pkg as (select * from dim_package where is_current),
        prod as (select * from dim_product where is_current),
        lab as (select * from dim_labeler where is_current),
        subs as (
            select ndc_product11, string_agg(substance_name || coalesce(' ' || strength || ' ' || strength_unit, ''),
                                             '; ' order by ordinal) as substances
            from bridge_product_substance where is_current group by all
        ),
        epc as (
            select ndc_product11, string_agg(class_name, '; ' order by class_name) as pharm_classes_epc
            from bridge_product_pharm_class where is_current and class_type = 'EPC' group by all
        ),
        rx as (
            select b.ndc11, string_agg(b.rxcui, '; ' order by b.rxcui) as rxcuis,
                   string_agg(c.name, '; ' order by b.rxcui) as rxnorm_names
            from bridge_ndc_rxcui b left join dim_rxnorm_concept c on c.rxcui = b.rxcui and c.is_current
            where b.is_current group by all
        ),
        hc as (
            select ndc11, string_agg(hcpcs_code, '; ' order by hcpcs_code) as hcpcs_codes
            from bridge_ndc_hcpcs where is_current group by all
        ),
        price as (
            select * from fact_nadac_price qualify row_number() over (partition by ndc11 order by effective_date desc) = 1
        )
        select pkg.ndc11, pkg.ndc11_hyphenated, pkg.ndc_as_delivered, pkg.ndc_layout, pkg.ndc12,
               pkg.directory_status, pkg.package_description, pkg.marketing_start_date, pkg.marketing_end_date,
               pkg.nsde_billing_unit, prod.ndc_product11, prod.proprietary_name, prod.nonproprietary_name,
               prod.dosage_form, prod.route_names, prod.marketing_category, prod.application_number,
               prod.dea_schedule, prod.labeler_code, lab.labeler_name, subs.substances, epc.pharm_classes_epc,
               rx.rxcuis, rx.rxnorm_names, hc.hcpcs_codes, price.nadac_per_unit, price.pricing_unit as nadac_pricing_unit,
               price.effective_date as nadac_effective_date
        from pkg
        left join prod on prod.ndc_product11 = pkg.ndc_product11
        left join lab on lab.labeler_code = prod.labeler_code
        left join subs on subs.ndc_product11 = pkg.ndc_product11
        left join epc on epc.ndc_product11 = pkg.ndc_product11
        left join rx on rx.ndc11 = pkg.ndc11
        left join hc on hc.ndc11 = pkg.ndc11
        left join price on price.ndc11 = pkg.ndc11
        order by pkg.ndc11""")
    _snapshot_tables(con, materialise)
    assert set(report) == set(GOLD_TABLES), set(GOLD_TABLES) ^ set(report)
    return report


def _snapshot_tables(con, materialise) -> None:
    """The build ledger in gold: every snapshot built, every file it read, every Medicaid quarter it loaded.

    dim_snapshot is the calendar the weekly change report runs on. A snapshot counts once it was
    built, whether or not anything in it changed. The baseline is the first snapshot with FDA
    package files; snapshots before it are pre_baseline and every one after it is a week.
    """
    materialise("fact_source_load", """
        select l.snapshot_date, l.family, l.file, l.sha256, l.bytes, l.url,
               try_cast(l.retrieved_at as timestamptz) as retrieved_at, l.last_modified,
               case when l.family = 'medrt' then r.medrt_version end as source_version
        from s_build_ledger l left join s_medrt_release r on r.snapshot_date = l.snapshot_date
        where l.file is not null
        order by l.snapshot_date, l.family nulls last, l.file""")
    materialise("dim_snapshot", """
        with built as (
            select snapshot_date from s_build_ledger
            union select distinct snapshot_date from s_package_status
            union select distinct snapshot_date from s_sdud
        ),
        fda as (select distinct snapshot_date from s_package_status),
        fam as (select snapshot_date, string_agg(distinct family, '; ' order by family) as families,
                       count(*) as file_count
                from fact_source_load group by snapshot_date),
        d as (
            select b.snapshot_date, f.snapshot_date is not null as has_fda_packages,
                   coalesce(fam.families, '') as families, coalesce(fam.file_count, 0) as file_count
            from built b left join fda f using (snapshot_date) left join fam using (snapshot_date)
            where b.snapshot_date is not null
        ),
        base as (select min(snapshot_date) as baseline from d where has_fda_packages)
        select snapshot_date,
               lag(snapshot_date) over (order by snapshot_date) as previous_snapshot_date,
               cast(row_number() over (order by snapshot_date) as int) as sequence,
               has_fda_packages, families, file_count,
               case when base.baseline is null or snapshot_date < base.baseline then 'pre_baseline'
                    when snapshot_date = base.baseline then 'baseline' else 'week' end as role,
               (select max(snapshot_date) from fda where fda.snapshot_date <= d.snapshot_date) as package_snapshot_date
        from d, base
        order by snapshot_date""")
    cols = ", ".join(f"coalesce(cast({c} as varchar), '')" for c in SDUD_CONTENT)
    materialise("fact_medicaid_load", f"""
        with rows as (
            select snapshot_date, year, quarter, md5(concat_ws('|', {cols})) as row_hash
            from s_sdud where year is not null and quarter is not null
        ),
        loads as (
            select snapshot_date, year, quarter, count(*) as row_count,
                   md5(string_agg(row_hash, '' order by row_hash)) as content_hash
            from rows group by snapshot_date, year, quarter
        ),
        files as (
            select snapshot_date, string_agg(file, '; ' order by file) as source_files,
                   string_agg(sha256, '; ' order by file) as source_sha256
            from fact_source_load where family = 'cms_sdud' group by snapshot_date
        ),
        h as (
            select *, lag(snapshot_date) over w as previous_load_snapshot_date,
                   lag(content_hash) over w as previous_content_hash
            from loads window w as (partition by year, quarter order by snapshot_date)
        )
        select h.snapshot_date, h.year, h.quarter, make_date(h.year, h.quarter * 3 - 2, 1) as quarter_start_date,
               h.row_count, h.content_hash,
               case when h.previous_load_snapshot_date is null then 'initial'
                    when h.content_hash <> h.previous_content_hash then 'refresh' else 'unchanged' end as load_type,
               h.previous_load_snapshot_date,
               files.source_files, files.source_sha256
        from h left join files using (snapshot_date)
        order by h.year, h.quarter, h.snapshot_date""")
