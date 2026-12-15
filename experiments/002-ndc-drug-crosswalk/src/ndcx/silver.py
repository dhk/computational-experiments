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
    "labeler": (scd2.SCD2Spec("labeler", ("labeler_code",), tracked=("labeler_name",)),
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
}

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
        self.write("labeler", f"""
            with counts as (
                select labeler_code, labeler_name, count(*) as n from s_product
                where labeler_name is not null group by all
            )
            select labeler_code, arg_max(labeler_name, (n, -length(labeler_name))) as labeler_name,
                   count(*)::int as distinct_names, date '{self.snap.isoformat()}' as snapshot_date
            from counts group by labeler_code order by labeler_code
        """)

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
    for step in (s.fda, s.nsde, s.package_status, s.rxnorm, s.medrt, s.mesh, s.nadac, s.asp, s.mdrp, s.sdud,
                 s.write_rejects, s.merge_histories):
        t0 = time.monotonic()
        log.info("silver %s: starting", step.__name__)
        step()
        log.info("silver %s: done in %.0fs", step.__name__, time.monotonic() - t0)
    return s.report
