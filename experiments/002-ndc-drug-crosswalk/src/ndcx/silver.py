"""Silver: typed tables per source, NDC normalisation, multi-valued splits, rejects, SCD2 histories.

Per-snapshot tables go to ``<silver_root>/<table>/<snapshot_date>/data.parquet``
and are written only when their source was present in that snapshot.
Histories are cumulative files, ``<silver_root>/<name>_history.parquet``, and a
history is merged only when its required source was present, so a missing
quarterly CMS file never reads as every row disappearing.

Supporting inputs (NSDE, the excluded-NDC files) are taken from the latest
partition at or before the snapshot, so a week without a fresh NSDE file does
not turn every package's NSDE dates to null. The report records which
partition each one came from.

Rejects (``rejects``) record the source table, line, field, value and a reason
code. CPT-coded rows in the ASP files are withheld with no value, because the
AMA's licence does not allow CPT to be redistributed (design note, section 4);
bronze, which is private, keeps them as delivered.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import date
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from . import ndc, scd2
from .bronze import partition_loaded

log = logging.getLogger("ndcx")

LEVEL_II = r"^[A-V][0-9]{4}$"          # HCPCS Level II: a letter and four digits
CPT_SHAPED = r"^[0-9]{4}[0-9AFMTU]$"   # CPT categories I-III and PLA codes: never published

_MACROS = """
create or replace macro pstr(s) as nullif(trim(s), '');
create or replace macro pdate(s) as cast(try_strptime(nullif(trim(s), ''),
    ['%Y%m%d', '%Y-%m-%d', '%m/%d/%Y', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M:%S',
     '%Y-%m-%dT%H:%M:%S.%f', '%m/%d/%Y %I:%M:%S %p']) as date);
create or replace macro pnum(s) as try_cast(replace(replace(nullif(trim(s), ''), ',', ''), '$', '') as double);
create or replace macro pdec(s) as try_cast(replace(replace(nullif(trim(s), ''), ',', ''), '$', '') as decimal(18, 5));
create or replace macro pbool(s) as case
    when upper(trim(s)) in ('Y', 'YES', 'TRUE', 'T', '1', 'X') then true
    when upper(trim(s)) in ('N', 'NO', 'FALSE', 'F', '0') then false end;
create or replace macro bad(raw, parsed) as nullif(trim(raw), '') is not null and parsed is null;
create or replace macro icd_lo(c) as case when c like '%-%' then split_part(c, '-', 1) else replace(c, '.', '') end;
create or replace macro icd_hi(c) as case when c like '%-%' then split_part(c, '-', 2) else replace(c, '.', '') end;
create or replace macro icd_nested(a, b) as case
    when a like '%-%' or b like '%-%'
        then left(icd_lo(a), 3) <= left(icd_hi(b), 3) and left(icd_lo(b), 3) <= left(icd_hi(a), 3)
    else starts_with(replace(a, '.', ''), replace(b, '.', '')) or starts_with(replace(b, '.', ''), replace(a, '.', '')) end;
"""

# name -> (spec, silver input table, required bronze source or sources, any one of which will do)
HISTORIES = {
    "package": (scd2.SCD2Spec(
        "package", ("ndc11",),
        tracked=("ndc_product11", "package_description", "sample_package", "marketing_start_date",
                 "marketing_end_date", "directory_status", "nsde_inactivation_date",
                 "nsde_reactivation_date", "nsde_billing_unit"),
        carried=("ndc_as_delivered", "ndc_layout", "ndc12")), "package_status", "fda_ndc_package"),
    "product": (scd2.SCD2Spec(
        "product", ("ndc_product11",),
        tracked=("product_type", "proprietary_name", "proprietary_name_suffix", "nonproprietary_name",
                 "dosage_form", "route_names", "marketing_category", "application_number",
                 "dea_schedule", "labeler_code", "directory_status", "marketing_start_date",
                 "marketing_end_date"),
        carried=("product_id", "labeler_name", "listing_certified_through")), "product", "fda_ndc_product"),
    # A labeler's name in another case or spacing is the same name: no new version, no labeler_renamed.
    "labeler": (scd2.SCD2Spec("labeler", ("labeler_code",), tracked=("labeler_name",), fold=("labeler_name",)),
                "labeler", "fda_ndc_product"),
    "product_substance": (scd2.SCD2Spec(
        "product_substance", ("ndc_product11", "substance_name"),
        tracked=("strength", "strength_unit"), carried=("ordinal",)), "product_substance", "fda_ndc_product"),
    "product_class": (scd2.SCD2Spec(
        "product_class", ("ndc_product11", "class_name"), tracked=("class_type",)),
        "product_pharm_class", "fda_ndc_product"),
    "ndc_rxcui": (scd2.SCD2Spec("ndc_rxcui", ("ndc11", "rxcui"), tracked=("mapping_source",)),
                  "ndc_rxcui", "rxnorm_rxnsat"),
    "ndc_hcpcs": (scd2.SCD2Spec(
        "ndc_hcpcs", ("ndc11", "hcpcs_code"),
        tracked=("bill_units", "bill_units_per_pkg", "pkg_size", "pkg_qty", "hcpcs_dosage"),
        carried=("effective_quarter",)), "asp_ndc_hcpcs", "cms_asp_ndc_hcpcs"),
    "mdrp": (scd2.SCD2Spec(
        "mdrp", ("ndc11",),
        tracked=("cod_status", "drug_category", "drug_type_indicator", "termination_date",
                 "reactivation_date", "unit_type", "units_per_pkg_size"),
        carried=("year", "quarter", "fda_product_name")), "mdrp_product", "cms_mdrp_product"),
    "rxnorm_concept": (scd2.SCD2Spec("rxnorm_concept", ("rxcui",), tracked=("tty", "name")),
                       "rxnorm_concept", "rxnorm_rxnconso"),
    "hcpcs": (scd2.SCD2Spec(
        "hcpcs", ("hcpcs_code",), tracked=("short_description", "hcpcs_code_dosage"),
        carried=("effective_quarter",)), "asp_payment_limit", "cms_asp_payment_limit"),
    "medrt_indication": (scd2.SCD2Spec(
        "medrt_indication", ("rxcui", "relation", "mesh_id"), tracked=("condition_name", "ingredient_name"),
        carried=("medrt_version",)), "medrt_indication", "medrt_association"),
    "mesh_concept_descriptor": (scd2.SCD2Spec(
        "mesh_concept_descriptor", ("mesh_id", "descriptor_id"),
        tracked=("descriptor_name", "record_type", "record_ui", "is_major_heading"),
        carried=("record_name", "record_class", "concept_name", "is_preferred_concept", "mesh_year")),
        "mesh_concept_descriptor", ("mesh_descriptor_concept", "mesh_scr_concept")),
    "icd10cm_code": (scd2.SCD2Spec(
        "icd10cm_code", ("icd10cm_code",),
        tracked=("description", "short_description", "level", "is_billable", "parent_code", "chapter_code",
                 "block_code"),
        carried=("code_compact", "chapter_title", "block_title", "category_code", "fiscal_year")),
        "icd10cm_code", ("icd10cm_order", "icd10cm_tabular")),
    "condition_icd10cm": (scd2.SCD2Spec(
        "condition_icd10cm", ("mesh_id", "source", "source_term_id", "icd10cm_code", "match_type"),
        tracked=("path_length", "via_term_id", "matched_mesh_id", "is_equivalent", "agreement"),
        carried=("source_term_name", "source_version")),
        "condition_icd10cm", ("medrt_association", "mesh_descriptor_concept", "mesh_scr_concept", "doid_term",
                              "mondo_term", "icd10cm_order", "icd10cm_tabular")),
}

# Disease ontologies read for the condition to ICD-10-CM mapping (docs/design/005-icd10cm-mapping.md):
# source name in silver and gold -> bronze table.
ONTOLOGIES = {"doid": "doid_term", "mondo": "mondo_term"}
# How far up an ontology's is_a links the mapping looks for a term that has ICD-10-CM codes.
ANCESTOR_MAX_HOPS = 12
ICD10CM_CODE = r"[A-Z][0-9][0-9A-Z](\.[0-9A-Z]{1,4})?"   # dotted, as NCHS prints it
ICD10CM_COMPACT = r"[A-Z][0-9][0-9A-Z][0-9A-Z]{0,4}"     # without the dot, as in the order file
ICD10CM_RANGE = r"[A-Z][0-9][0-9A-Z]-[A-Z][0-9][0-9A-Z]"  # a block or chapter, for example E08-E13

# MED-RT relations published: an ingredient's reference indications. CI_with (contraindications),
# may_diagnose and the class relations stay in bronze (docs/design/003-medrt-indications.md).
MEDRT_RELATIONS = ("may_treat", "may_prevent")


def history_path(silver_root: Path, name: str) -> Path:
    return Path(silver_root) / f"{name}_history.parquet"


def partition(root: Path, table: str, snapshot_date: date) -> Path:
    return Path(root) / table / snapshot_date.isoformat() / "data.parquet"


def latest_partition(root: Path, table: str, snapshot_date: date) -> Path | None:
    d = Path(root) / table
    if not d.exists():
        return None
    dates = sorted(p.name for p in d.iterdir() if p.name <= snapshot_date.isoformat()
                   and partition_loaded(p) is not None)
    return d / dates[-1] / "data.parquet" if dates else None


def ndc_lookup(con: duckdb.DuckDBPyConnection, name: str, values_sql: str, kind: str) -> None:
    """Register ``name``: one row per distinct raw value with its normalised forms or a reason.

    ``values_sql`` selects one text column ``raw`` (or ``lab``, ``prod``, ``pkg``
    for ``kind='segments'``). Normalising distinct values in Python keeps one
    implementation of the rules (``ndc.py``) and stays fast on large files.
    """
    rows = con.sql(f"select distinct * from ({values_sql})").fetchall()
    out = {k: [] for k in ("raw", "lab", "prod", "pkg", "ndc11", "ndc_as_delivered", "ndc_layout",
                           "ndc12", "ndc_product11", "labeler_code", "repaired", "reason")}
    for r in rows:
        if kind == "segments":
            raw, lab, prod, pkg = r[0], r[1], r[2], r[3]
        else:
            raw, lab, prod, pkg = r[0], None, None, None
        res, reason = None, None
        try:
            if kind == "package":
                res = ndc.package(raw)
            elif kind == "segments":
                res = ndc.package(raw) if raw and raw.strip() else ndc.from_segments(lab, prod, pkg)
            elif kind == "product":
                p11 = ndc.product(raw)
                res = ndc.PackageNDC(raw.strip(), "", None, "", p11, p11[:5])
            else:
                raise ValueError(kind)
            if kind != "product" and res.ndc11 is None:
                reason, res = "ndc_six_digit_labeler", None
        except ndc.NDCError as e:
            reason = e.reason
        out["raw"].append(raw)
        out["lab"].append(lab)
        out["prod"].append(prod)
        out["pkg"].append(pkg)
        out["ndc11"].append(res.ndc11 if res else None)
        out["ndc_as_delivered"].append(res.as_delivered if res else None)
        out["ndc_layout"].append(res.layout if res else None)
        out["ndc12"].append(res.ndc12 if res else None)
        out["ndc_product11"].append(res.product11 if res else None)
        out["labeler_code"].append(res.labeler_code if res else None)
        out["repaired"].append(res.repaired if res else None)
        out["reason"].append(reason)
    con.register(name, pa.table(out, schema=pa.schema(
        [pa.field(k, pa.bool_() if k == "repaired" else pa.string()) for k in out])))


def labeler_sql(snapshot_date: date) -> str:
    """One name per labeler code, from ``s_product``.

    Spellings that differ only in case or spacing count together. The name with the most products wins,
    then the shorter, then the first in sort order; within the winner, the most used spelling, then the
    first in sort order. Every tie ends in a sort on the text itself, so two builds of the same files pick
    the same name.
    """
    return f"""
        with counts as (
            select labeler_code, labeler_name, {scd2.fold_sql('labeler_name')} as name_key, count(*) as n
            from s_product where labeler_name is not null group by all
        ),
        names as (
            select labeler_code, name_key, sum(n) as key_n, count(*) as spellings,
                   arg_min(labeler_name, (-n, labeler_name)) as spelling
            from counts group by labeler_code, name_key
        )
        select labeler_code, arg_min(spelling, (-key_n, length(name_key), name_key)) as labeler_name,
               sum(spellings)::int as distinct_names, date '{snapshot_date.isoformat()}' as snapshot_date
        from names group by labeler_code order by labeler_code
    """


class Silver:
    def __init__(self, bronze_root: Path, silver_root: Path, snapshot_date: date, present: dict[str, bool]):
        self.bronze_root, self.silver_root = Path(bronze_root), Path(silver_root)
        self.snap = snapshot_date
        self.present = present
        self.con = duckdb.connect()
        self.con.sql(_MACROS)
        self.rejects: list[str] = []
        self.report: dict = {"tables": {}, "inputs": {}}

    # -- helpers ---------------------------------------------------------
    def bronze(self, table: str, latest: bool = False) -> bool:
        """Register bronze ``table`` as a view; ``latest`` allows an earlier partition."""
        p = partition(self.bronze_root, table, self.snap)
        if partition_loaded(p.parent) is None:
            p = latest_partition(self.bronze_root, table, self.snap) if latest else None
        if p is None:
            self.con.sql(f"create or replace temp view {table} as select null as _none where false")
            return False
        self.con.sql(f"create or replace temp view {table} as select * from read_parquet('{p}')")
        self.report["inputs"][table] = p.parent.name
        return True

    def reject(self, table: str, field: str, value_sql: str, reason_sql: str, where: str,
               source: str | None = None) -> None:
        self.rejects.append(f"""
            select '{table}' as source_table, _line_number as line_number, '{field}' as field,
                   cast({value_sql} as varchar) as value, cast({reason_sql} as varchar) as reason
            from {source or table} where {where}""")

    def reject_dates(self, table: str, cols: list[str]) -> None:
        for c in cols:
            self.reject(table, c, c, "'bad_date'", f"bad({c}, pdate({c}))")

    def latest_silver(self, table: str) -> str | None:
        """A view of silver ``table``: this run's partition, or else the latest one at or before the snapshot."""
        if table in self.report["tables"]:
            return f"s_{table}"
        d = self.silver_root / table
        dates = sorted(p.name for p in d.iterdir()
                       if p.name <= self.snap.isoformat() and (p / "data.parquet").exists()) if d.exists() else []
        if not dates:
            return None
        self.con.sql(f"create or replace temp view l_{table} as "
                     f"select * from read_parquet('{d / dates[-1] / 'data.parquet'}')")
        self.report["inputs"][f"silver/{table}"] = dates[-1]
        return f"l_{table}"

    def write(self, name: str, sql: str) -> pa.Table:
        t = self.con.sql(sql).to_arrow_table()
        out = partition(self.silver_root, name, self.snap)
        out.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(t, out, compression="zstd")
        self.con.register(f"s_{name}", t)
        self.report["tables"][name] = t.num_rows
        return t

    # -- FDA NDC Directory ------------------------------------------------
    def fda(self) -> None:
        if not self.bronze("fda_ndc_product"):
            return
        self.bronze("fda_ndc_package")
        excluded = self.bronze("fda_ndc_excluded_product", latest=True)
        self.bronze("fda_ndc_excluded_package", latest=True)
        con = self.con
        con.sql(f"""
            create or replace temp view products_all as
            select *, 'fda_ndc_product' as _tbl, 0 as _rank from fda_ndc_product
            {"union all by name select *, 'fda_ndc_excluded_product', 1 from fda_ndc_excluded_product" if excluded else ""}
        """)
        con.sql(f"""
            create or replace temp view packages_all as
            select *, 'fda_ndc_package' as _tbl, 0 as _rank from fda_ndc_package
            {"union all by name select *, 'fda_ndc_excluded_package', 1 from fda_ndc_excluded_package" if excluded else ""}
        """)
        ndc_lookup(con, "prod_ndc", "select productndc as raw from products_all", "product")
        ndc_lookup(con, "pkg_ndc", "select ndcpackagecode as raw from packages_all", "package")
        con.sql("""
            create or replace temp view products_typed as
            select p.*, n.ndc_product11, n.labeler_code, n.reason as ndc_reason,
                   case when p._rank = 0 then 'listed'
                        else 'excluded_' || coalesce(upper(pstr(p.ndc_exclude_flag)), 'unknown') end as directory_status,
                   row_number() over (partition by n.ndc_product11 order by p._rank, p.productid, p._line_number) as _dup
            from products_all p left join prod_ndc n on n.raw is not distinct from p.productndc
        """)
        for tbl in ("fda_ndc_product", "fda_ndc_excluded_product"):
            self.reject(tbl, "productndc", "productndc", "ndc_reason",
                        f"ndc_reason is not null and _tbl = '{tbl}'", "products_typed")
            self.reject(tbl, "productndc", "productndc", "'duplicate_key'",
                        f"ndc_reason is null and _dup > 1 and _tbl = '{tbl}'", "products_typed")
            self.reject_dates_from(tbl, "products_typed",
                                   ["startmarketingdate", "endmarketingdate", "listing_record_certified_through"])
        self.write("product", """
            select ndc_product11, labeler_code, pstr(productndc) as product_ndc_as_delivered,
                   pstr(productid) as product_id, pstr(producttypename) as product_type,
                   pstr(proprietaryname) as proprietary_name, pstr(proprietarynamesuffix) as proprietary_name_suffix,
                   pstr(nonproprietaryname) as nonproprietary_name, pstr(dosageformname) as dosage_form,
                   pstr(routename) as route_names, pdate(startmarketingdate) as marketing_start_date,
                   pdate(endmarketingdate) as marketing_end_date, pstr(marketingcategoryname) as marketing_category,
                   pstr(applicationnumber) as application_number, pstr(labelername) as labeler_name,
                   pstr(deaschedule) as dea_schedule, upper(pstr(ndc_exclude_flag)) as ndc_exclude_flag,
                   directory_status, pdate(listing_record_certified_through) as listing_certified_through,
                   pstr(substancename) as _substances, pstr(active_numerator_strength) as _strengths,
                   pstr(active_ingred_unit) as _units, pstr(pharm_classes) as _classes,
                   date '{snap}' as snapshot_date
            from products_typed where ndc_reason is null and _dup = 1
            order by ndc_product11
        """.replace("{snap}", self.snap.isoformat()))
        # The raw multi-valued columns are split below, then dropped from the written table.
        self.con.register("s_product_full", self.con.sql("select * from s_product").to_arrow_table())
        self.write("product", "select * exclude (_substances, _strengths, _units, _classes) from s_product_full")
        self.split_product_fields()

        con.sql("""
            create or replace temp view packages_typed as
            select k.*, n.ndc11, n.ndc_as_delivered, n.ndc_layout, n.ndc12, n.ndc_product11, n.reason as ndc_reason,
                   case when k._rank = 0 then 'listed'
                        else 'excluded_' || coalesce(upper(pstr(k.ndc_exclude_flag)), 'unknown') end as directory_status,
                   row_number() over (partition by n.ndc11 order by k._rank, k.productid, k._line_number) as _dup
            from packages_all k left join pkg_ndc n on n.raw is not distinct from k.ndcpackagecode
        """)
        for tbl in ("fda_ndc_package", "fda_ndc_excluded_package"):
            self.reject(tbl, "ndcpackagecode", "ndcpackagecode", "ndc_reason",
                        f"ndc_reason is not null and _tbl = '{tbl}'", "packages_typed")
            self.reject(tbl, "ndcpackagecode", "ndcpackagecode", "'duplicate_key'",
                        f"ndc_reason is null and _dup > 1 and _tbl = '{tbl}'", "packages_typed")
            self.reject_dates_from(tbl, "packages_typed", ["startmarketingdate", "endmarketingdate"])
        self.write("package", f"""
            select ndc11, ndc_as_delivered, ndc_layout, ndc12, ndc_product11, pstr(productid) as product_id,
                   pstr(packagedescription) as package_description,
                   pdate(startmarketingdate) as marketing_start_date, pdate(endmarketingdate) as marketing_end_date,
                   upper(pstr(ndc_exclude_flag)) as ndc_exclude_flag, pbool(sample_package) as sample_package,
                   directory_status, date '{self.snap.isoformat()}' as snapshot_date
            from packages_typed where ndc_reason is null and _dup = 1
            order by ndc11
        """)
        self.write("labeler", labeler_sql(self.snap))

    def reject_dates_from(self, table: str, view: str, cols: list[str]) -> None:
        for c in cols:
            self.reject(table, c, c, "'bad_date'", f"_tbl = '{table}' and bad({c}, pdate({c}))", view)

    def split_product_fields(self) -> None:
        """FDA packs several values into one field: ``; `` between substances, strengths,
        units and routes, and ``, `` between pharmacologic classes, each ending ``[EPC]``,
        ``[MoA]``, ``[PE]`` or ``[CS]``."""
        rows = self.con.sql("select ndc_product11, _substances, _strengths, _units, _classes, route_names "
                            "from s_product_full").fetchall()
        sub = {k: [] for k in ("ndc_product11", "ordinal", "substance_name", "strength", "strength_value",
                               "strength_unit")}
        cls = {k: [] for k in ("ndc_product11", "class_name", "class_type")}
        rte = {k: [] for k in ("ndc_product11", "route_name")}
        mismatched, unparsed = [], []
        for p11, subs, strengths, units, classes, routes in rows:
            names = [s.strip() for s in (subs or "").split(";") if s.strip()]
            st = [s.strip() for s in (strengths or "").split(";")] if strengths else []
            un = [s.strip() for s in (units or "").split(";")] if units else []
            aligned = len(st) == len(names) and len(un) == len(names)
            if names and not aligned:
                mismatched.append(p11)
            seen = set()
            for i, name in enumerate(names):
                if name.upper() in seen:
                    continue
                seen.add(name.upper())
                strength = st[i] if aligned else None
                sub["ndc_product11"].append(p11)
                sub["ordinal"].append(i + 1)
                sub["substance_name"].append(name)
                sub["strength"].append(strength or None)
                try:
                    sub["strength_value"].append(float(strength) if strength else None)
                except ValueError:
                    sub["strength_value"].append(None)
                sub["strength_unit"].append((un[i] or None) if aligned else None)
            seen = set()
            for part in re.split(r"(?<=\])\s*,\s*", classes or ""):
                part = part.strip()
                if not part:
                    continue
                m = re.fullmatch(r"(.+?)\s*\[(EPC|MoA|PE|CS|EXT)\]", part, flags=re.I)
                if not m:
                    unparsed.append((p11, part))
                    continue
                key = m.group(1).strip().upper()
                if key in seen:
                    continue
                seen.add(key)
                cls["ndc_product11"].append(p11)
                cls["class_name"].append(m.group(1).strip())
                cls["class_type"].append({"moa": "MoA"}.get(m.group(2).lower(), m.group(2).upper()))
            seen = set()
            for r in (routes or "").split(";"):
                r = r.strip()
                if r and r.upper() not in seen:
                    seen.add(r.upper())
                    rte["ndc_product11"].append(p11)
                    rte["route_name"].append(r)
        snap = self.snap.isoformat()
        for name, data, types in (
            ("product_substance", sub, {"ordinal": pa.int32(), "strength_value": pa.float64()}),
            ("product_pharm_class", cls, {}),
            ("product_route", rte, {}),
        ):
            schema = pa.schema([pa.field(k, types.get(k, pa.string())) for k in data])
            self.con.register(f"_{name}", pa.table(data, schema=schema))
            self.write(name, f"select *, date '{snap}' as snapshot_date from _{name}")
        if mismatched or unparsed:
            vals = [(p, "substancename", None, "substance_strength_count_mismatch") for p in mismatched]
            vals += [(p, "pharm_classes", part, "pharm_class_unparsed") for p, part in unparsed]
            self.con.register("_split_rejects", pa.table({
                "ndc_product11": [v[0] for v in vals], "field": [v[1] for v in vals],
                "value": [v[2] for v in vals], "reason": [v[3] for v in vals]}))
            self.rejects.append("""
                select 'fda_ndc_product' as source_table, null::bigint as line_number, field,
                       coalesce(value, ndc_product11) as value, reason from _split_rejects""")

    # -- NSDE and the package status that drives package history -----------
    def nsde(self) -> None:
        if not self.bronze("fda_nsde", latest=True):
            return
        con = self.con
        ndc_lookup(con, "nsde_item", "select item_code as raw from fda_nsde", "package")
        ndc_lookup(con, "nsde_n11", "select ndc11 as raw from fda_nsde", "package")
        con.sql("""
            create or replace temp view nsde_typed as
            select s.*, i.ndc11 as item_ndc11, n.ndc11 as n11, i.reason as item_reason, n.reason as n11_reason,
                   row_number() over (partition by n.ndc11, (i.ndc11 is null or i.ndc11 = n.ndc11)
                                      order by pdate(s.marketing_start_date) desc nulls last,
                                      s._line_number desc) as _dup
            from fda_nsde s
            left join nsde_item i on i.raw is not distinct from s.item_code
            left join nsde_n11 n on n.raw is not distinct from s.ndc11
        """)
        # An earlier partition's rejects were recorded when it was current; don't repeat them.
        if self.report["inputs"].get("fda_nsde") == self.snap.isoformat():
            self.reject("fda_nsde", "ndc11", "ndc11", "n11_reason", "n11_reason is not null", "nsde_typed")
            self.reject("fda_nsde", "ndc11", "ndc11 || ' vs ' || item_code", "'nsde_ndc11_disagrees'",
                        "n11_reason is null and item_ndc11 is not null and item_ndc11 <> n11", "nsde_typed")
            self.reject("fda_nsde", "ndc11", "ndc11", "'duplicate_key'",
                        "n11_reason is null and (item_ndc11 is null or item_ndc11 = n11) and _dup > 1", "nsde_typed")
            for c in ("marketing_start_date", "marketing_end_date", "inactivation_date", "reactivation_date"):
                self.reject("fda_nsde", c, c, "'bad_date'", f"bad({c}, pdate({c}))")
        self.write("nsde", f"""
            select n11 as ndc11, pstr(item_code) as item_code, pstr(proprietary_name) as proprietary_name,
                   pstr(product_type) as product_type, pstr(marketing_category) as marketing_category,
                   pstr(application_number_or_citation) as application_number, pstr(dosage_form) as dosage_form,
                   pdate(marketing_start_date) as marketing_start_date, pdate(marketing_end_date) as marketing_end_date,
                   upper(pstr(billing_unit)) as billing_unit, pdate(inactivation_date) as inactivation_date,
                   pdate(reactivation_date) as reactivation_date, date '{self.snap.isoformat()}' as snapshot_date
            from nsde_typed
            where n11_reason is null and (item_ndc11 is null or item_ndc11 = n11) and _dup = 1
            order by ndc11
        """)

    def package_status(self) -> None:
        """One row per ndc11 known to the Directory or to NSDE: the input to package history."""
        if "package" not in self.report["tables"]:
            return
        if "nsde" in self.report["tables"]:
            self.con.sql("""
                create or replace temp view nsde_side as
                select ndc11, inactivation_date as nsde_inactivation_date, reactivation_date as nsde_reactivation_date,
                       billing_unit as nsde_billing_unit, marketing_start_date as nsde_start,
                       marketing_end_date as nsde_end, item_code as nsde_item_code
                from s_nsde
            """)
        else:
            self.con.sql("""
                create or replace temp view nsde_side as
                select null::varchar as ndc11, null::date as nsde_inactivation_date,
                       null::date as nsde_reactivation_date, null::varchar as nsde_billing_unit,
                       null::date as nsde_start, null::date as nsde_end, null::varchar as nsde_item_code
                where false
            """)
        self.write("package_status", f"""
            select coalesce(p.ndc11, n.ndc11) as ndc11,
                   coalesce(p.ndc_product11, substr(n.ndc11, 1, 9)) as ndc_product11,
                   p.package_description, p.sample_package,
                   coalesce(p.marketing_start_date, n.nsde_start) as marketing_start_date,
                   coalesce(p.marketing_end_date, n.nsde_end) as marketing_end_date,
                   coalesce(p.directory_status, 'absent') as directory_status,
                   n.nsde_inactivation_date, n.nsde_reactivation_date, n.nsde_billing_unit,
                   coalesce(p.ndc_as_delivered, n.nsde_item_code, n.ndc11) as ndc_as_delivered,
                   coalesce(p.ndc_layout, case when n.nsde_item_code is null then '5-4-2' end) as ndc_layout,
                   coalesce(p.ndc12, '0' || coalesce(p.ndc11, n.ndc11)) as ndc12,
                   date '{self.snap.isoformat()}' as snapshot_date
            from s_package p full outer join nsde_side n on n.ndc11 = p.ndc11
            order by 1
        """)
        # NSDE-only rows: recover layout from NSDE's hyphenated item code where it has one.
        t = self.con.sql("select * from s_package_status").to_arrow_table()
        layouts = []
        for raw, lay in zip(t.column("ndc_as_delivered").to_pylist(), t.column("ndc_layout").to_pylist()):
            if lay is None and raw and "-" in raw:
                try:
                    lay = ndc.package(raw).layout
                except ndc.NDCError:
                    pass
            layouts.append(lay)
        t = t.set_column(t.schema.get_field_index("ndc_layout"), "ndc_layout", pa.array(layouts, pa.string()))
        self.con.register("_ps", t)
        self.write("package_status", "select * from _ps")

    # -- RxNorm --------------------------------------------------------------
    def rxnorm(self) -> None:
        snap = self.snap.isoformat()
        if self.bronze("rxnorm_rxnconso"):
            self.write("rxnorm_concept", f"""
                select rxcui, tty, str as name, sab, date '{snap}' as snapshot_date
                from rxnorm_rxnconso where sab = 'RXNORM' and coalesce(suppress, 'N') = 'N'
                qualify row_number() over (partition by rxcui order by tty in ('SY', 'TMSY', 'PSN'), rxaui) = 1
                order by rxcui
            """)
        if self.bronze("rxnorm_rxnsat"):
            self.con.sql("""
                create or replace temp view rx_ndc as
                select *, regexp_full_match(trim(atv), '[0-9]{11}') as ok
                from rxnorm_rxnsat where atn = 'NDC' and sab = 'RXNORM' and coalesce(suppress, 'N') = 'N'
            """)
            self.reject("rxnorm_rxnsat", "atv", "atv", "'ndc_not_11_digits'", "not ok", "rx_ndc")
            self.write("ndc_rxcui", f"""
                select distinct trim(atv) as ndc11, rxcui, 'RXNORM' as mapping_source, date '{snap}' as snapshot_date
                from rx_ndc where ok order by 1, 2
            """)
        if self.bronze("rxnorm_rxnrel"):
            self.write("rxnorm_relationship", f"""
                select distinct rxcui1, rela, rxcui2, date '{snap}' as snapshot_date
                from rxnorm_rxnrel where sab = 'RXNORM' and pstr(rela) is not null
                  and pstr(rxcui1) is not null and pstr(rxcui2) is not null
                order by 1, 2, 3
            """)

    # -- VA MED-RT ----------------------------------------------------------------
    def medrt(self) -> None:
        """Ingredient to condition links: MED-RT may_treat and may_prevent, RxNorm RxCUI to MeSH ID.

        The release version comes from the XML file's name (Core_MEDRT_YYYY.MM.DD_XML.xml).
        A key repeated in the file (same RxCUI, relation and MeSH ID, for example with a
        different qualifier) is kept once and counted in the report.
        """
        if not self.bronze("medrt_association"):
            return
        rels = ", ".join(f"'{r}'" for r in MEDRT_RELATIONS)
        self.con.sql(f"""
            create or replace temp view medrt_typed as
            select *, pstr(from_code) as rxcui, pstr(name) as relation, upper(pstr(to_code)) as mesh_id,
                   nullif(regexp_extract(_source_member, '([0-9]{{4}}\\.[0-9]{{2}}\\.[0-9]{{2}})', 1), '')
                       as medrt_version,
                   case when not regexp_full_match(coalesce(pstr(from_code), ''), '[0-9]+') then 'rxcui_not_numeric'
                        -- MED-RT gives MeSH concept IDs (M + 7 or 9 digits, for example M0027589);
                        -- descriptor (D...) and supplementary (C...) IDs are accepted too.
                        when not regexp_full_match(coalesce(upper(pstr(to_code)), ''),
                                                   'M[0-9]{{7}}([0-9]{{2}})?|[CD][0-9]{{6}}([0-9]{{3}})?')
                            then 'mesh_id_malformed' end as medrt_reason
            from medrt_association
            where pstr(name) in ({rels}) and lower(pstr(from_namespace)) = 'rxnorm'
              and lower(pstr(to_namespace)) = 'mesh'
        """)
        for reason, field in (("rxcui_not_numeric", "from_code"), ("mesh_id_malformed", "to_code")):
            self.reject("medrt_association", field, field, "medrt_reason", f"medrt_reason = '{reason}'",
                        "medrt_typed")
        t = self.write("medrt_indication", f"""
            select rxcui, relation, mesh_id, pstr(to_name) as condition_name, pstr(from_name) as ingredient_name,
                   medrt_version, date '{self.snap.isoformat()}' as snapshot_date
            from medrt_typed where medrt_reason is null
            qualify row_number() over (partition by rxcui, relation, mesh_id order by _line_number) = 1
            order by rxcui, relation, mesh_id
        """)
        valid = self.con.sql("select count(*) from medrt_typed where medrt_reason is null").fetchone()[0]
        self.report["medrt"] = {"links": t.num_rows, "duplicates_collapsed": valid - t.num_rows,
                                "versions": sorted({v for v in t.column("medrt_version").to_pylist() if v})}

    # -- NLM MeSH ----------------------------------------------------------------
    def mesh(self) -> None:
        """MeSH concept (M...) to descriptor (D...): one row per concept and descriptor it rolls up to.

        A concept in a descriptor record belongs to that descriptor. A concept in a
        supplementary concept record (C...) rolls up to each descriptor the record is
        indexed under (its HeadingMappedTo list), so it can have several; NLM's ``*``
        marks a major heading. A heading repeated with different qualifiers is kept
        once. Descriptor and supplementary files arrive on their own schedules, so a
        snapshot holding either one is merged with the latest partition of the other.
        """
        if not (self.present.get("mesh_descriptor_concept") or self.present.get("mesh_scr_concept")):
            return
        has_desc = self.bronze("mesh_descriptor_concept", latest=True)
        has_scr = self.bronze("mesh_scr_concept", latest=True) and self.bronze("mesh_scr_heading", latest=True)
        # NLM's older IDs have 7 digits after the M; newer ones 9 (M000615203), like D and C's 6 and 9.
        concept_ok, descriptor_ok = "'M[0-9]{7}([0-9]{2})?'", "'D[0-9]{6}([0-9]{3})?'"
        year = "nullif(regexp_extract(_source_member, '(desc|supp)([0-9]{4})', 2), '')"
        parts = []
        if has_desc:
            self.con.sql(f"""
                create or replace temp view mesh_desc_typed as
                select *, upper(pstr(concept_ui)) as mesh_id, upper(pstr(descriptor_ui)) as descriptor_id,
                       {year} as mesh_year,
                       case when not regexp_full_match(coalesce(upper(pstr(concept_ui)), ''), {concept_ok})
                                then 'mesh_concept_ui_malformed'
                            when not regexp_full_match(coalesce(upper(pstr(descriptor_ui)), ''), {descriptor_ok})
                                then 'mesh_descriptor_ui_malformed' end as mesh_reason
                from mesh_descriptor_concept""")
            parts.append("""
                select mesh_id, descriptor_id, pstr(descriptor_name) as descriptor_name, 'descriptor' as record_type,
                       descriptor_id as record_ui, pstr(descriptor_name) as record_name,
                       pstr(descriptor_class) as record_class, pstr(concept_name) as concept_name,
                       pbool(preferred_concept_yn) as is_preferred_concept, false as is_major_heading, mesh_year
                from mesh_desc_typed where mesh_reason is null""")
            if self.present.get("mesh_descriptor_concept"):
                for reason, field in (("mesh_concept_ui_malformed", "concept_ui"),
                                      ("mesh_descriptor_ui_malformed", "descriptor_ui")):
                    self.reject("mesh_descriptor_concept", field, field, "mesh_reason",
                                f"mesh_reason = '{reason}'", "mesh_desc_typed")
        if has_scr:
            self.con.sql(f"""
                create or replace temp view mesh_scr_typed as
                select c.*, upper(pstr(c.concept_ui)) as mesh_id, upper(pstr(c.supplemental_record_ui)) as record_ui,
                       {year} as mesh_year,
                       case when not regexp_full_match(coalesce(upper(pstr(c.concept_ui)), ''), {concept_ok})
                            then 'mesh_concept_ui_malformed' end as mesh_reason
                from mesh_scr_concept c""")
            self.con.sql(f"""
                create or replace temp view mesh_heading_typed as
                select h.*, upper(pstr(h.supplemental_record_ui)) as record_ui,
                       upper(ltrim(pstr(h.descriptor_ui), '*')) as descriptor_id,
                       starts_with(coalesce(pstr(h.descriptor_ui), ''), '*') as is_major_heading,
                       case when not regexp_full_match(coalesce(upper(ltrim(pstr(h.descriptor_ui), '*')), ''),
                                                       {descriptor_ok})
                            then 'mesh_descriptor_ui_malformed' end as mesh_reason
                from mesh_scr_heading h""")
            parts.append("""
                select c.mesh_id, h.descriptor_id, pstr(h.descriptor_name) as descriptor_name,
                       'supplementary' as record_type, c.record_ui, pstr(c.supplemental_record_name) as record_name,
                       pstr(c.scr_class) as record_class, pstr(c.concept_name) as concept_name,
                       pbool(c.preferred_concept_yn) as is_preferred_concept, h.is_major_heading, c.mesh_year
                from mesh_scr_typed c join mesh_heading_typed h on h.record_ui = c.record_ui
                where c.mesh_reason is null and h.mesh_reason is null""")
            if self.present.get("mesh_scr_concept"):
                self.reject("mesh_scr_concept", "concept_ui", "concept_ui", "mesh_reason",
                            "mesh_reason = 'mesh_concept_ui_malformed'", "mesh_scr_typed")
                self.reject("mesh_scr_heading", "descriptor_ui", "descriptor_ui", "mesh_reason",
                            "mesh_reason = 'mesh_descriptor_ui_malformed'", "mesh_heading_typed")
        if not parts:
            return
        t = self.write("mesh_concept_descriptor", f"""
            with m as ({" union all ".join(parts)})
            select mesh_id, descriptor_id, arg_max(descriptor_name, is_major_heading) as descriptor_name,
                   any_value(record_type) as record_type, any_value(record_ui) as record_ui,
                   any_value(record_name) as record_name, any_value(record_class) as record_class,
                   any_value(concept_name) as concept_name, bool_or(is_preferred_concept) as is_preferred_concept,
                   bool_or(is_major_heading) as is_major_heading, max(mesh_year) as mesh_year,
                   date '{self.snap.isoformat()}' as snapshot_date
            from m group by mesh_id, descriptor_id order by mesh_id, descriptor_id""")
        report = {"mappings": t.num_rows,
                  "concepts": self.con.sql("select count(distinct mesh_id) from s_mesh_concept_descriptor").fetchone()[0],
                  "years": sorted({y for y in t.column("mesh_year").to_pylist() if y})}
        if has_scr:
            report["scr_concepts_without_heading"] = self.con.sql("""
                select count(distinct c.mesh_id) from mesh_scr_typed c
                where c.mesh_reason is null
                  and not exists (select 1 from mesh_heading_typed h where h.record_ui = c.record_ui
                                  and h.mesh_reason is null)""").fetchone()[0]
        self.report["mesh"] = report

    # -- Disease ontologies (DOID, Mondo) -----------------------------------------
    def ontology(self) -> None:
        """MeSH and ICD-10-CM cross-references, and is_a links, from the DOID and Mondo OBO files.

        Bronze holds one row per tag line. ``disease_xref`` keeps each term's MESH and ICD10CM
        cross-references with the term's name, whether it is obsolete, the release, and Mondo's
        qualifier block; ``is_equivalent`` is true where Mondo marks the link
        ``source="MONDO:equivalentTo"``, false where it does not, and null for DOID, which has no
        such mark. ICD-10-CM codes are written dotted (E11.9) or, for a block, as a range
        (E08-E13). The two ontologies arrive on their own schedules, so a snapshot holding either
        one is merged with the latest partition of the other.
        """
        if not any(self.present.get(t) for t in ONTOLOGIES.values()):
            return
        parts = [f"select '{src}' as source, * from {table}" for src, table in ONTOLOGIES.items()
                 if self.bronze(table, latest=True)]
        if not parts:
            return
        self.con.sql("create or replace temp view onto_tags as " + " union all ".join(parts))
        self.con.sql("""
            create or replace temp table onto_terms as
            select source, term_id, any_value(ontology_version) as ontology_version,
                   arg_min(pstr(value), _line_number) filter (where tag = 'name') as term_name,
                   coalesce(bool_or(tag = 'is_obsolete' and lower(pstr(value)) = 'true'), false) as is_obsolete
            from onto_tags where term_id is not null group by source, term_id""")
        self.con.sql(f"""
            create or replace temp view onto_xref_typed as
            select t.source, t.term_id, t._line_number, pstr(t.value) as value, t.qualifiers,
                   upper(split_part(pstr(t.value), ':', 1)) as xref_system,
                   upper(regexp_extract(pstr(t.value), '^[^:]+:(\\S+)', 1)) as code_raw
            from onto_tags t
            where t.tag = 'xref' and upper(split_part(pstr(t.value), ':', 1)) in ('MESH', 'ICD10CM')""")
        self.con.sql(f"""
            create or replace temp view onto_xref_checked as
            select *,
                   case when xref_system = 'MESH' and regexp_full_match(code_raw, '[CD][0-9]{{6}}([0-9]{{3}})?')
                            then code_raw
                        when xref_system = 'ICD10CM' and regexp_full_match(code_raw, '{ICD10CM_RANGE}')
                            then code_raw
                        when xref_system = 'ICD10CM' and regexp_full_match(code_raw, '{ICD10CM_CODE}')
                            then code_raw
                        when xref_system = 'ICD10CM' and regexp_full_match(code_raw, '{ICD10CM_COMPACT}')
                            then left(code_raw, 3) || case when length(code_raw) > 3
                                                          then '.' || substr(code_raw, 4) else '' end
                   end as xref_code
            from onto_xref_typed""")
        for src, table in ONTOLOGIES.items():
            if self.present.get(table):
                self.reject(table, "value", "value", "'ontology_xref_malformed'",
                            f"source = '{src}' and xref_code is null", "onto_xref_checked")
        version = ("coalesce(nullif(regexp_extract(o.ontology_version, '([0-9]{4}-[0-9]{2}-[0-9]{2})', 1), ''), "
                   "o.ontology_version)")
        snap = f"date '{self.snap.isoformat()}'"
        self.write("disease_xref", f"""
            select x.source, {version} as source_version, x.term_id, o.term_name, o.is_obsolete,
                   x.xref_system, x.xref_code, x.qualifiers as xref_qualifier,
                   case when x.source = 'mondo'
                        then coalesce(x.qualifiers, '') like '%MONDO:equivalentTo%' end as is_equivalent,
                   x._line_number as line_number, {snap} as snapshot_date
            from onto_xref_checked x join onto_terms o on o.source = x.source and o.term_id = x.term_id
            where x.xref_code is not null
            qualify row_number() over (partition by x.source, x.term_id, x.xref_system, x.xref_code
                                       order by is_equivalent desc nulls last, x._line_number) = 1
            order by x.source, x.term_id, x.xref_system, x.xref_code""")
        self.write("disease_isa", f"""
            select distinct source, term_id as child_id, regexp_extract(pstr(value), '^(\\S+)', 1) as parent_id,
                   {snap} as snapshot_date
            from onto_tags where tag = 'is_a' and term_id is not null and pstr(value) is not null
            order by source, child_id, parent_id""")
        report = {}
        for src in ONTOLOGIES:
            r = self.con.sql(f"""
                select count(*) filter (where not o.is_obsolete),
                       count(*) filter (where o.is_obsolete),
                       count(*) filter (where not o.is_obsolete and exists (
                           select 1 from s_disease_xref x where x.source = o.source and x.term_id = o.term_id
                             and x.xref_system = 'ICD10CM')),
                       count(*) filter (where not o.is_obsolete and exists (
                           select 1 from s_disease_xref x where x.source = o.source and x.term_id = o.term_id
                             and x.xref_system = 'MESH')),
                       any_value({version})
                from onto_terms o where o.source = '{src}'""").fetchone()
            if r[0] or r[1]:
                report[src] = {"terms": r[0], "obsolete_terms": r[1], "terms_with_icd10cm": r[2],
                               "terms_with_mesh": r[3], "version": r[4]}
        self.report["ontology"] = report

    # -- CDC NCHS ICD-10-CM --------------------------------------------------------
    def icd10cm(self) -> None:
        """ICD-10-CM codes from the NCHS order file, with their block and chapter from the tabular list.

        One row per chapter, block, three-character category, subcategory and billable code. The
        order file lists every category, subcategory and code with its titles and a billable flag;
        the tabular list says which block (section) and chapter each category sits in. A code's
        parent is the longest shorter code in the file that it starts with; a category's is its
        block, a block's its chapter. The fiscal year is the last four-digit year in the order
        file's name (NCHS names them icd10cm-order-2027.txt and the like). The two files come in
        separate zips, so a snapshot holding either one is merged with the latest of the other.
        """
        if not (self.present.get("icd10cm_order") or self.present.get("icd10cm_tabular")):
            return
        if not self.bronze("icd10cm_order", latest=True):
            self.report["icd10cm"] = {"skipped": "no ICD-10-CM order file loaded yet"}
            return
        has_tab = self.bronze("icd10cm_tabular", latest=True)
        self.con.sql(f"""
            create or replace temp view icd_order_typed as
            select *, upper(replace(pstr(code), '.', '')) as compact,
                   try_cast(nullif(regexp_extract(_source_member, '([0-9]{{4}})[^0-9]*$', 1), '') as integer)
                       as fiscal_year,
                   case when not regexp_full_match(coalesce(upper(replace(pstr(code), '.', '')), ''),
                                                   '{ICD10CM_COMPACT}') then 'icd10cm_code_malformed'
                        when coalesce(pstr(header_flag), '') not in ('0', '1') then 'icd10cm_flag_malformed'
                   end as icd_reason
            from icd10cm_order""")
        if self.present.get("icd10cm_order"):
            self.reject("icd10cm_order", "code", "code", "icd_reason",
                        "icd_reason = 'icd10cm_code_malformed'", "icd_order_typed")
            self.reject("icd10cm_order", "header_flag", "header_flag", "icd_reason",
                        "icd_reason = 'icd10cm_flag_malformed'", "icd_order_typed")
        self.con.sql("""
            create or replace temp table icd_o as
            select compact, left(compact, 3) || case when length(compact) > 3 then '.' || substr(compact, 4)
                                                     else '' end as dotted,
                   pstr(long_description) as description, pstr(short_description) as short_description,
                   pstr(header_flag) = '1' as is_billable, fiscal_year
            from icd_order_typed where icd_reason is null
            qualify row_number() over (partition by compact order by _line_number) = 1""")
        range_re = ICD10CM_RANGE
        if has_tab:
            self.con.sql(f"""
                create or replace temp table icd_tab as
                with t as (
                    select upper(pstr(category_code)) as category_code, upper(pstr(section_id)) as block_code,
                           pstr(section_title) as block_title, pstr(chapter_number) as chapter_number,
                           nullif(regexp_extract(pstr(chapter_title), '\\(({range_re})\\)\\s*$', 1), '') as ch_range,
                           trim(regexp_replace(pstr(chapter_title), '\\s*\\({range_re}\\)\\s*$', '')) as chapter_title
                    from icd10cm_tabular
                )
                select category_code, block_code, block_title, chapter_title,
                       coalesce(ch_range, left(min(block_code) over (partition by chapter_number), 3) || '-'
                                || right(max(block_code) over (partition by chapter_number), 3)) as chapter_code
                from t
                qualify row_number() over (partition by category_code order by block_code) = 1""")
        else:
            self.con.sql("""create or replace temp table icd_tab as
                select null::varchar as category_code, null::varchar as block_code, null::varchar as block_title,
                       null::varchar as chapter_title, null::varchar as chapter_code where false""")
        snap = f"date '{self.snap.isoformat()}'"
        t = self.write("icd10cm_code", f"""
            with fy as (select max(fiscal_year) as fiscal_year from icd_o),
            parent as (
                select c.compact, arg_max(p.dotted, length(p.compact)) as parent_code
                from icd_o c join icd_o p on left(p.compact, 3) = left(c.compact, 3)
                     and length(p.compact) < length(c.compact) and starts_with(c.compact, p.compact)
                group by c.compact
            ),
            codes as (
                select o.dotted as icd10cm_code, o.compact as code_compact, o.description, o.short_description,
                       case when length(o.compact) = 3 then 'category' when o.is_billable then 'code'
                            else 'subcategory' end as level,
                       o.is_billable,
                       case when length(o.compact) = 3 then t.block_code else p.parent_code end as parent_code,
                       t.chapter_code, t.chapter_title, t.block_code, t.block_title,
                       left(o.compact, 3) as category_code, o.fiscal_year, 3 as rank
                from icd_o o left join parent p on p.compact = o.compact
                left join icd_tab t on t.category_code = left(o.compact, 3)
            ),
            blocks as (
                select block_code as icd10cm_code, block_code as code_compact, any_value(block_title) as description,
                       null::varchar as short_description, 'block' as level, false as is_billable,
                       any_value(chapter_code) as parent_code, any_value(chapter_code) as chapter_code,
                       any_value(chapter_title) as chapter_title, block_code, any_value(block_title) as block_title,
                       null::varchar as category_code, (select fiscal_year from fy) as fiscal_year, 2 as rank
                from icd_tab where block_code is not null group by block_code
            ),
            chapters as (
                select chapter_code as icd10cm_code, chapter_code as code_compact,
                       any_value(chapter_title) as description, null::varchar as short_description,
                       'chapter' as level, false as is_billable, null::varchar as parent_code, chapter_code,
                       any_value(chapter_title) as chapter_title, null::varchar as block_code,
                       null::varchar as block_title, null::varchar as category_code,
                       (select fiscal_year from fy) as fiscal_year, 1 as rank
                from icd_tab where chapter_code is not null group by chapter_code
            )
            select * exclude (rank), {snap} as snapshot_date
            from (select * from chapters union all select * from blocks union all select * from codes)
            qualify row_number() over (partition by icd10cm_code order by rank) = 1
            order by icd10cm_code""")
        r = self.con.sql("""
            select count(*) filter (where level not in ('chapter', 'block')), count(*) filter (where is_billable),
                   count(*) filter (where level = 'category'), count(*) filter (where level = 'block'),
                   count(*) filter (where level = 'chapter'),
                   count(*) filter (where level = 'category' and block_code is null)
            from s_icd10cm_code""").fetchone()
        self.report["icd10cm"] = {
            "codes": r[0], "billable": r[1], "categories": r[2], "blocks": r[3], "chapters": r[4],
            "categories_without_block": r[5], "tabular_list": has_tab,
            "fiscal_years": sorted({y for y in t.column("fiscal_year").to_pylist() if y is not None})}

    # -- MED-RT condition to ICD-10-CM ---------------------------------------------
    def icd10cm_map(self) -> None:
        """MED-RT conditions (MeSH) to ICD-10-CM, through DOID and Mondo (docs/design/005-icd10cm-mapping.md).

        A condition's MeSH ID, and the descriptor and record IDs it rolls up to in the latest MeSH,
        are looked up in each ontology's MESH cross-references (Mondo's links marked obsolete are
        not used, nor are obsolete terms). A matched term's own ICD10CM cross-references are
        ``exact`` (``range`` for a block, ``broader`` or ``narrower`` where Mondo's qualifier says
        so); a term with none takes the codes of its nearest is_a ancestors that have some
        (``ancestor``, with ``path_length`` the number of hops). Codes not in the ICD-10-CM release
        are left out and counted. Both ontologies' rows are kept, and ``agreement`` compares each
        row with the other ontology's own (non-ancestor) codes for the condition. Rebuilt whole
        whenever any input is in the snapshot, from the latest partition of each.
        """
        inputs = HISTORIES["condition_icd10cm"][2]
        if not any(self.present.get(t) for t in inputs):
            return
        views = {t: self.latest_silver(t) for t in
                 ("medrt_indication", "mesh_concept_descriptor", "disease_xref", "disease_isa", "icd10cm_code")}
        missing = sorted(t for t, v in views.items() if v is None)
        if missing:
            self.report["icd10cm_map"] = {"skipped": f"no silver {', '.join(missing)} yet"}
            return
        med, mcd, xref, isa, icd = (views[t] for t in
                                    ("medrt_indication", "mesh_concept_descriptor", "disease_xref", "disease_isa",
                                     "icd10cm_code"))
        con = self.con
        con.sql(f"create or replace temp table map_cond as select distinct mesh_id from {med}")
        con.sql(f"""
            create or replace temp table map_keys as
            select mesh_id, mesh_id as mesh_key from map_cond
            union select c.mesh_id, m.descriptor_id from map_cond c join {mcd} m on m.mesh_id = c.mesh_id
            union select c.mesh_id, m.record_ui from map_cond c join {mcd} m on m.mesh_id = c.mesh_id
                  where m.record_ui is not null""")
        con.sql(f"""
            create or replace temp table map_hit as
            select k.mesh_id, x.source, x.term_id as source_term_id, any_value(x.term_name) as source_term_name,
                   min(k.mesh_key) as matched_mesh_id
            from map_keys k join {xref} x on x.xref_system = 'MESH' and x.xref_code = k.mesh_key
            where not x.is_obsolete and coalesce(x.xref_qualifier, '') not ilike '%obsolete%'
            group by k.mesh_id, x.source, x.term_id""")
        con.sql(f"""
            create or replace temp table map_icd as
            select x.source, x.term_id, x.xref_code as code, x.xref_qualifier, x.is_equivalent
            from {xref} x
            where x.xref_system = 'ICD10CM' and not x.is_obsolete
              and coalesce(x.xref_qualifier, '') not ilike '%obsolete%'
              and x.xref_code in (select icd10cm_code from {icd})""")
        con.sql(f"""
            create or replace temp table map_walk as
            with recursive walk(source, start_id, term_id, depth) as (
                select distinct source, source_term_id, source_term_id, 0 from map_hit
                union
                select w.source, w.start_id, i.parent_id, w.depth + 1
                from walk w join {isa} i on i.source = w.source and i.child_id = w.term_id
                where w.depth < {ANCESTOR_MAX_HOPS}
            )
            select source, start_id, term_id, min(depth) as depth from walk
            where not exists (select 1 from {xref} x where x.source = walk.source and x.term_id = walk.term_id
                              and x.is_obsolete)
            group by source, start_id, term_id""")
        snap = f"date '{self.snap.isoformat()}'"
        con.sql(f"""
            create or replace temp table map_rows as
            with direct as (
                select h.mesh_id, h.source, h.source_term_id, h.source_term_name, h.matched_mesh_id,
                       c.code as icd10cm_code,
                       case when c.code like '%-%' then 'range'
                            when lower(coalesce(c.xref_qualifier, '')) like '%broad%' then 'broader'
                            when lower(coalesce(c.xref_qualifier, '')) like '%narrow%' then 'narrower'
                            else 'exact' end as match_type,
                       0 as path_length, h.source_term_id as via_term_id, c.is_equivalent
                from map_hit h join map_icd c on c.source = h.source and c.term_id = h.source_term_id
            ),
            anc as (
                select w.source, w.start_id, w.term_id, w.depth from map_walk w
                where w.depth > 0
                  and exists (select 1 from map_icd c where c.source = w.source and c.term_id = w.term_id)
                  and not exists (select 1 from map_icd c where c.source = w.source and c.term_id = w.start_id)
                qualify w.depth = min(w.depth) over (partition by w.source, w.start_id)
            ),
            ancestor as (
                select h.mesh_id, h.source, h.source_term_id, h.source_term_name, h.matched_mesh_id,
                       c.code as icd10cm_code, 'ancestor' as match_type, a.depth as path_length,
                       a.term_id as via_term_id, c.is_equivalent
                from map_hit h join anc a on a.source = h.source and a.start_id = h.source_term_id
                join map_icd c on c.source = a.source and c.term_id = a.term_id
            )
            select mesh_id, source, source_term_id, any_value(source_term_name) as source_term_name,
                   min(matched_mesh_id) as matched_mesh_id, icd10cm_code, match_type,
                   min(path_length) as path_length, min(via_term_id) as via_term_id,
                   bool_or(is_equivalent) as is_equivalent
            from (select * from direct union all select * from ancestor)
            group by mesh_id, source, source_term_id, icd10cm_code, match_type""")
        t = self.write("condition_icd10cm", f"""
            with own as (select distinct mesh_id, source, icd10cm_code from map_rows where match_type <> 'ancestor'),
            ver as (select source, max(source_version) as source_version from {xref} group by source)
            select r.mesh_id, r.source, r.source_term_id, r.source_term_name, v.source_version, r.matched_mesh_id,
                   r.icd10cm_code, r.match_type, r.path_length, r.via_term_id, r.is_equivalent,
                   case when r.match_type = 'ancestor' then null
                        when not exists (select 1 from own o where o.mesh_id = r.mesh_id and o.source <> r.source)
                            then 'single_source'
                        when exists (select 1 from own o where o.mesh_id = r.mesh_id and o.source <> r.source
                                     and o.icd10cm_code = r.icd10cm_code) then 'agree'
                        when exists (select 1 from own o where o.mesh_id = r.mesh_id and o.source <> r.source
                                     and icd_nested(o.icd10cm_code, r.icd10cm_code)) then 'nested'
                        else 'disagree' end as agreement,
                   {snap} as snapshot_date
            from map_rows r left join ver v on v.source = r.source
            order by r.mesh_id, r.source, r.source_term_id, r.icd10cm_code, r.match_type""")
        con.sql(f"""
            create or replace temp view map_unknown as
            select x.source, x.line_number as _line_number, x.xref_code
            from {xref} x
            where x.xref_system = 'ICD10CM' and not x.is_obsolete
              and x.xref_code not in (select icd10cm_code from {icd})""")
        if any(self.present.get(t) for t in (*ONTOLOGIES.values(), "icd10cm_order", "icd10cm_tabular")):
            for src, table in ONTOLOGIES.items():
                self.reject(table, "value", "xref_code", "'icd10cm_code_unknown'", f"source = '{src}'", "map_unknown")
        self.report["icd10cm_map"] = self._map_coverage(t, xref)

    def _map_coverage(self, t: pa.Table, xref: str) -> dict:
        """Coverage of the condition to ICD-10-CM mapping, the figures the pipeline's guard compares."""
        con = self.con
        own = "match_type <> 'ancestor'"
        cov = {"conditions": con.sql("select count(*) from map_cond").fetchone()[0], "rows": t.num_rows,
               "sources": {}}
        for src in ONTOLOGIES:
            r = con.sql(f"""
                select (select count(distinct mesh_id) from map_hit where source = '{src}'),
                       count(distinct mesh_id) filter (where {own}),
                       count(distinct icd10cm_code) filter (where {own}),
                       count(distinct mesh_id) filter (where match_type = 'ancestor'),
                       count(distinct mesh_id) filter (where {own} and is_equivalent),
                       (select count(*) from map_unknown where source = '{src}')
                from s_condition_icd10cm where source = '{src}'""").fetchone()
            cov["sources"][src] = {"conditions_matched": r[0], "conditions_with_own_codes": r[1], "own_codes": r[2],
                                   "conditions_ancestor_only": r[3], "conditions_with_equivalent_codes": r[4],
                                   "codes_not_in_icd10cm": r[5]}
        r = con.sql(f"""
            with c as (
                select mesh_id,
                       bool_or({own}) as any_own,
                       bool_or({own} and (source = 'doid' or is_equivalent)) as any_own_equivalent,
                       count(distinct source) filter (where {own}) as own_sources,
                       bool_or({own} and agreement = 'agree') as agree,
                       bool_or({own} and agreement = 'nested') as nested
                from s_condition_icd10cm group by mesh_id
            )
            select count(*), count(*) filter (where any_own), count(*) filter (where any_own_equivalent),
                   count(*) filter (where own_sources = 2),
                   count(*) filter (where own_sources = 2 and agree),
                   count(*) filter (where own_sources = 2 and not agree and nested),
                   count(*) filter (where own_sources = 2 and not agree and not nested)
            from c""").fetchone()
        cov |= {"conditions_with_any_code": r[0], "conditions_with_own_codes": r[1],
                "conditions_with_own_codes_equivalent_only": r[2], "conditions_coded_by_both": r[3],
                "both_agree": r[4], "both_nested": r[5], "both_disagree": r[6]}
        # From the latest disease_xref partition, not this snapshot's ontology report: a snapshot that
        # doesn't refresh an ontology has no ontology report, and the guard needs the figure every time.
        # Zero for an ontology with none, so the guard sees a total loss rather than a missing figure.
        cov["terms_with_icd10cm"] = {src: 0 for src in ONTOLOGIES} | dict(con.sql(f"""
            select source, count(distinct term_id) from {xref}
            where xref_system = 'ICD10CM' and not is_obsolete group by source order by source""").fetchall())
        return cov

    # -- CMS -------------------------------------------------------------------
    def nadac(self) -> None:
        if not self.bronze("cms_nadac"):
            return
        ndc_lookup(self.con, "nadac_ndc", "select ndc as raw from cms_nadac", "package")
        self.con.sql("""
            create or replace temp view nadac_typed as
            select b.*, n.ndc11, n.repaired, n.reason as ndc_reason from cms_nadac b
            left join nadac_ndc n on n.raw is not distinct from b.ndc
        """)
        self.reject("cms_nadac", "ndc", "ndc", "ndc_reason", "ndc_reason is not null", "nadac_typed")
        self.reject("cms_nadac", "nadac_per_unit", "nadac_per_unit", "'bad_number'",
                    "bad(nadac_per_unit, pdec(nadac_per_unit))", "nadac_typed")
        for c in ("effective_date", "as_of_date", "corresponding_generic_drug_effective_date"):
            self.reject("cms_nadac", c, c, "'bad_date'", f"bad({c}, pdate({c}))", "nadac_typed")
        self.reject("cms_nadac", "effective_date", "effective_date", "'missing_effective_date'",
                    "ndc_reason is null and pdate(effective_date) is null and pstr(effective_date) is null",
                    "nadac_typed")
        self.write("nadac", f"""
            select distinct ndc11, repaired as ndc_zero_padded, pstr(ndc_description) as ndc_description,
                   pdec(nadac_per_unit) as nadac_per_unit, pdate(effective_date) as effective_date,
                   upper(pstr(pricing_unit)) as pricing_unit, upper(pstr(pharmacy_type_indicator)) as pharmacy_type_indicator,
                   pbool(otc) as otc, pstr(explanation_code) as explanation_code,
                   pstr(classification_for_rate_setting) as classification_for_rate_setting,
                   pdec(corresponding_generic_drug_nadac_per_unit) as corresponding_generic_nadac_per_unit,
                   pdate(corresponding_generic_drug_effective_date) as corresponding_generic_effective_date,
                   pdate(as_of_date) as as_of_date, date '{self.snap.isoformat()}' as snapshot_date
            from nadac_typed where ndc_reason is null and pdate(effective_date) is not null
            order by ndc11, effective_date
        """)

    def _quarter_sql(self) -> str:
        """Effective quarter: from the file name (``..._2026q1.csv``), else the snapshot's quarter."""
        rx = "'(?i)(20[0-9]{2})[ _-]?q([1-4])'"
        q = (self.snap.month - 1) // 3 + 1
        return (f"coalesce(nullif(regexp_extract(_source_member, {rx}, 1) || 'Q' || "
                f"regexp_extract(_source_member, {rx}, 2), 'Q'), '{self.snap.year}Q{q}')")

    def asp(self) -> None:
        snap = self.snap.isoformat()
        if self.bronze("cms_asp_payment_limit"):
            self.con.sql(f"""
                create or replace temp view asp_typed as
                select *, upper(pstr(hcpcs_code)) as code, {self._quarter_sql()} as eq
                from cms_asp_payment_limit
            """)
            self.reject("cms_asp_payment_limit", "hcpcs_code", "null", "'cpt_withheld'",
                        f"regexp_full_match(coalesce(code, ''), '{CPT_SHAPED}')", "asp_typed")
            self.reject("cms_asp_payment_limit", "hcpcs_code", "hcpcs_code", "'hcpcs_not_level_ii'",
                        f"not regexp_full_match(coalesce(code, ''), '{CPT_SHAPED}') "
                        f"and not regexp_full_match(coalesce(code, ''), '{LEVEL_II}')", "asp_typed")
            self.reject("cms_asp_payment_limit", "payment_limit", "payment_limit", "'bad_number'",
                        f"regexp_full_match(coalesce(code, ''), '{LEVEL_II}') and bad(payment_limit, pnum(payment_limit))",
                        "asp_typed")
            self.write("asp_payment_limit", f"""
                select code as hcpcs_code, eq as effective_quarter, pstr(short_description) as short_description,
                       pstr(hcpcs_code_dosage) as hcpcs_code_dosage,
                       try_cast(pnum(payment_limit) as decimal(18, 3)) as payment_limit,
                       try_cast(pnum(co_insurance_percentage) as decimal(9, 3)) as co_insurance_percentage,
                       date '{snap}' as snapshot_date
                from asp_typed where regexp_full_match(coalesce(code, ''), '{LEVEL_II}')
                qualify row_number() over (partition by code, eq order by _line_number) = 1
                order by 1
            """)
        if self.bronze("cms_asp_ndc_hcpcs"):
            ndc_lookup(self.con, "asp_ndc", "select ndc as raw from cms_asp_ndc_hcpcs", "package")
            self.con.sql(f"""
                create or replace temp view xwalk_typed as
                select b.*, upper(pstr(b.hcpcs_code)) as code, {self._quarter_sql()} as eq,
                       n.ndc11, n.ndc_as_delivered, n.reason as ndc_reason
                from cms_asp_ndc_hcpcs b left join asp_ndc n on n.raw is not distinct from b.ndc
            """)
            level2 = f"regexp_full_match(coalesce(code, ''), '{LEVEL_II}')"
            self.reject("cms_asp_ndc_hcpcs", "hcpcs_code", "null", "'cpt_withheld'",
                        f"regexp_full_match(coalesce(code, ''), '{CPT_SHAPED}')", "xwalk_typed")
            self.reject("cms_asp_ndc_hcpcs", "hcpcs_code", "hcpcs_code", "'hcpcs_not_level_ii'",
                        f"not regexp_full_match(coalesce(code, ''), '{CPT_SHAPED}') and not {level2}", "xwalk_typed")
            self.reject("cms_asp_ndc_hcpcs", "ndc", "ndc", "ndc_reason", f"{level2} and ndc_reason is not null",
                        "xwalk_typed")
            self.write("asp_ndc_hcpcs", f"""
                select ndc11, code as hcpcs_code, eq as effective_quarter, ndc_as_delivered,
                       pstr(drug_name) as drug_name, pstr(labeler_name) as labeler_name,
                       pstr(hcpcs_dosage) as hcpcs_dosage, pnum(pkg_size) as pkg_size, pnum(pkg_qty) as pkg_qty,
                       pnum(billunits) as bill_units, pnum(billunitspkg) as bill_units_per_pkg,
                       date '{snap}' as snapshot_date
                from xwalk_typed where {level2} and ndc_reason is null
                qualify row_number() over (partition by ndc11, code order by _line_number) = 1
                order by 1, 2
            """)

    def mdrp(self) -> None:
        if not self.bronze("cms_mdrp_product"):
            return
        ndc_lookup(self.con, "mdrp_ndc", "select ndc as raw, labeler_code as lab, product_code as prod, "
                                         "package_size_code as pkg from cms_mdrp_product", "segments")
        self.con.sql("""
            create or replace temp view mdrp_typed as
            select b.*, n.ndc11, n.reason as ndc_reason,
                   row_number() over (partition by n.ndc11 order by try_cast(b.year as int) desc nulls last,
                                      try_cast(b.quarter as int) desc nulls last, b._line_number desc) as _dup
            from cms_mdrp_product b left join mdrp_ndc n
              on n.raw is not distinct from b.ndc and n.lab is not distinct from b.labeler_code
             and n.prod is not distinct from b.product_code and n.pkg is not distinct from b.package_size_code
        """)
        self.reject("cms_mdrp_product", "ndc", "ndc", "ndc_reason", "ndc_reason is not null", "mdrp_typed")
        for c in ("termination_date", "fda_approval_date", "market_date", "reactivation_date"):
            self.reject("cms_mdrp_product", c, c, "'bad_date'", f"bad({c}, pdate({c}))", "mdrp_typed")
        self.write("mdrp_product", f"""
            select ndc11, try_cast(year as int) as year, try_cast(quarter as int) as quarter,
                   pstr(labeler_name) as labeler_name, pstr(drug_category) as drug_category,
                   pstr(drug_type_indicator) as drug_type_indicator, pdate(termination_date) as termination_date,
                   upper(pstr(unit_type)) as unit_type, pnum(units_per_pkg_size) as units_per_pkg_size,
                   pdate(fda_approval_date) as fda_approval_date, pdate(market_date) as market_date,
                   pstr(fda_therapeutic_equivalence_code) as fda_therapeutic_equivalence_code,
                   pstr(fda_product_name) as fda_product_name, pstr(cod_status) as cod_status,
                   pstr(fda_application_number) as fda_application_number,
                   pdate(reactivation_date) as reactivation_date,
                   pstr(line_extension_drug_indicator) as line_extension_drug_indicator,
                   date '{self.snap.isoformat()}' as snapshot_date
            from mdrp_typed where ndc_reason is null and _dup = 1 order by ndc11
        """)

    def sdud(self) -> None:
        """Medicaid State Drug Utilization Data. CMS suppresses counts under 11 before
        publishing; suppressed cells stay null here and are never imputed."""
        if not self.bronze("cms_sdud"):
            return
        ndc_lookup(self.con, "sdud_ndc", "select ndc as raw, labeler_code as lab, product_code as prod, "
                                         "package_size as pkg from cms_sdud", "segments")
        self.con.sql("""
            create or replace temp view sdud_typed as
            select b.*, n.ndc11, n.reason as ndc_reason, upper(pstr(b.state)) as st,
                   try_cast(b.year as int) as yr, try_cast(b.quarter as int) as qtr,
                   upper(pstr(b.utilization_type)) as ut,
                   row_number() over (partition by n.ndc11, upper(pstr(b.state)), try_cast(b.year as int),
                                      try_cast(b.quarter as int), upper(pstr(b.utilization_type))
                                      order by b._line_number) as _dup
            from cms_sdud b left join sdud_ndc n
              on n.raw is not distinct from b.ndc and n.lab is not distinct from b.labeler_code
             and n.prod is not distinct from b.product_code and n.pkg is not distinct from b.package_size
        """)
        self.reject("cms_sdud", "ndc", "ndc", "ndc_reason", "ndc_reason is not null", "sdud_typed")
        self.reject("cms_sdud", "quarter", "coalesce(year, '') || 'Q' || coalesce(quarter, '')", "'bad_period'",
                    "ndc_reason is null and (yr is null or qtr not between 1 and 4)", "sdud_typed")
        self.reject("cms_sdud", "ndc", "ndc11 || ' ' || st || ' ' || yr || 'Q' || qtr || ' ' || ut",
                    "'duplicate_key'", "ndc_reason is null and yr is not null and qtr between 1 and 4 and "
                    "_dup > 1", "sdud_typed")
        self.write("sdud", f"""
            select ndc11, ut as utilization_type, st as state, st = 'XX' as is_national_total,
                   yr as year, qtr as quarter, make_date(yr, qtr * 3 - 2, 1) as quarter_start_date,
                   coalesce(pbool(suppression_used), false) as suppressed, pstr(product_name) as product_name,
                   pnum(units_reimbursed) as units_reimbursed,
                   try_cast(pnum(number_of_prescriptions) as bigint) as number_of_prescriptions,
                   try_cast(pnum(total_amount_reimbursed) as decimal(18, 2)) as total_amount_reimbursed,
                   try_cast(pnum(medicaid_amount_reimbursed) as decimal(18, 2)) as medicaid_amount_reimbursed,
                   try_cast(pnum(non_medicaid_amount_reimbursed) as decimal(18, 2)) as non_medicaid_amount_reimbursed,
                   date '{self.snap.isoformat()}' as snapshot_date
            from sdud_typed where ndc_reason is null and yr is not null and qtr between 1 and 4
              and _dup = 1
            order by ndc11, state, year, quarter, utilization_type
        """)

    # -- rejects, histories -------------------------------------------------------
    def write_rejects(self) -> None:
        body = "\nunion all ".join(self.rejects) if self.rejects else \
            "select null::varchar as source_table, null::bigint as line_number, null::varchar as field, " \
            "null::varchar as value, null::varchar as reason where false"
        t = self.write("rejects", f"""
            select date '{self.snap.isoformat()}' as snapshot_date, * from ({body})
            order by source_table, line_number, field
        """)
        counts: dict[str, int] = {}
        for r in t.column("reason").to_pylist():
            counts[r] = counts.get(r, 0) + 1
        self.report["rejects_by_reason"] = dict(sorted(counts.items()))

    def merge_histories(self) -> None:
        merged = {}
        for name, (spec, table, required) in HISTORIES.items():
            needed = (required,) if isinstance(required, str) else required
            if not any(self.present.get(r) for r in needed) or table not in self.report["tables"]:
                merged[name] = "skipped: source absent"
                continue
            path = history_path(self.silver_root, name)
            history = pq.read_table(path) if path.exists() else None
            snap_tbl = pq.read_table(partition(self.silver_root, table, self.snap))
            new = scd2.merge(spec, history, snap_tbl, self.snap)
            if new is not history:
                pq.write_table(new, path, compression="zstd")
            merged[name] = new.num_rows
        self.report["histories"] = merged


def build_silver(bronze_root: Path, silver_root: Path, snapshot_date: date, present: dict[str, bool]) -> dict:
    s = Silver(bronze_root, silver_root, snapshot_date, present)
    for step in (s.fda, s.nsde, s.package_status, s.rxnorm, s.medrt, s.mesh, s.ontology, s.icd10cm,
                 s.icd10cm_map, s.nadac, s.asp, s.mdrp, s.sdud, s.write_rejects, s.merge_histories):
        t0 = time.monotonic()
        log.info("silver %s: starting", step.__name__)
        step()
        log.info("silver %s: done in %.0fs", step.__name__, time.monotonic() - t0)
    return s.report
