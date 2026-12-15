"""Weekly change report: what is new, changed or no longer listed between consecutive snapshots.

Reads gold Parquet (and, where present, the raw snapshots' manifests for source dates).
Gold keeps full SCD2 history, so every week since the first snapshot can be rebuilt
from the latest gold alone; the report is rewritten whole on every export.

One file per snapshot after the first, ``changes/<snapshot_date>.json``, plus
``changes/index.json`` listing every week with its counts, newest first, the fixed
list of change codes and what every count counts.

What a week holds (``prev`` is the snapshot before ``cur``):

- Sources: each source's file as used for ``cur`` (the snapshot it was fetched in,
  the server's Last-Modified date) and, where the data carries one, its own as-of
  date or version. The week is when we first observed a change; where the source
  gives its own date for it (a marketing start or end date, a NADAC effective date)
  that date is on the item as ``source_date``.
- Products (dim_product): new, no longer listed (directory status left ``listed``),
  listed again, changed, and filled in (only blank fields gained a value).
- Packages (fact_package_change, the published change log): the same, by change type.
- Labelers renamed, pharmacologic classes added or removed, RxNorm links added or
  removed (fact_package_change). Links that arrive or leave with their product or
  package are left out: they would repeat the product or package line.
- NADAC: each package's price in ``prev`` against ``cur`` (fact_package_snapshot).
- Medicaid: the quarters loaded or refreshed in the week. Gold keeps only the latest
  load, so a refreshed quarter cannot be told apart from a new one.
- Conditions (bridge_ingredient_condition, MED-RT with its MeSH descriptor).

Every item carries a ``code`` from CHANGE_CODES and an ``event_id``
(``<snapshot_date>:<code>:<key>``) that is the same on every rebuild of the same data.

A source's first load is a baseline, not a change: its rows are counted under
``baseline`` and kept out of the headline counts.

"No longer listed" describes FDA's directory, not the market: the NDC Directory
reflects what labelers report, so leaving it is not proof that a product was withdrawn.

Revisions: when a week's report differs from the one in the previous export, the
week's ``version`` goes up, ``revised_at`` and a reason are recorded in
``revisions``, and the earlier file is kept as ``changes/revisions/<date>.v<n>.json``.

The first snapshot has no week: there is nothing to compare it with.
"""

from __future__ import annotations

import fnmatch
import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

import duckdb

CHANGES_FORMAT_VERSION = 1

# dim_product's tracked fields, in display order. listing_certified_through is a
# carried column (it moves for every product each year) and is deliberately left out.
PRODUCT_FIELDS = ("proprietary_name", "proprietary_name_suffix", "nonproprietary_name", "dosage_form",
                  "route_names", "product_type", "marketing_category", "application_number", "dea_schedule",
                  "labeler_code", "directory_status", "marketing_start_date", "marketing_end_date")
PACKAGE_FIELDS = ("ndc_product11", "package_description", "sample_package", "marketing_start_date",
                  "marketing_end_date", "directory_status", "nsde_inactivation_date",
                  "nsde_reactivation_date", "nsde_billing_unit")

PACKAGE_NEW = ("new", "reappeared")
PACKAGE_NO_LONGER_LISTED = ("discontinued", "excluded", "removed")
PACKAGE_CHANGED = ("package_changed", "reactivated", "status_changed")

# The fixed list of change codes. A code is never reused for another meaning; a new kind
# of change gets a new code. code: (unit, meaning)
CHANGE_CODES = {
    "product_new": ("product", "A product in the FDA NDC Directory for the first time."),
    "product_no_longer_listed": ("product", ("A product whose directory status left \"listed\": it dropped out "
                                  "of the directory or moved to the excluded list. Not proof of withdrawal.")),
    "product_listed_again": ("product", "A product listed again after a gap or an exclusion."),
    "product_changed": ("product", "A listed product with at least one tracked field changed."),
    "product_filled_in": ("product", "A product whose only edits were blank fields gaining a value."),
    "package_new": ("package", "A package (NDC-11) seen for the first time."),
    "package_reappeared": ("package", "A package seen again after it dropped out of the source files."),
    "package_no_longer_listed": ("package", ("A package the labeler's listing no longer includes. "
                                  "Not proof of withdrawal.")),
    "package_excluded": ("package", "A package moved to FDA's excluded list."),
    "package_removed": ("package", "A package that dropped out of every source file."),
    "package_changed": ("package", "A package with at least one tracked field changed, status unchanged."),
    "package_reactivated": ("package", "A package whose directory status went back to \"listed\"."),
    "package_status_changed": ("package", "A package whose directory status changed between non-listed states."),
    "package_filled_in": ("package", "A package whose only edits were blank fields gaining a value."),
    "labeler_renamed": ("labeler", "A labeler code whose name changed."),
    "class_added": ("product and class", "A pharmacologic class added to a product that was already listed."),
    "class_removed": ("product and class", "A pharmacologic class removed from a product that stays listed."),
    "rxnorm_added": ("package and RxCUI", "An RxNorm concept linked to a package that was already there."),
    "rxnorm_removed": ("package and RxCUI", "An RxNorm concept unlinked from a package that stays."),
    "nadac_rose": ("package", "A package's NADAC per unit higher than in the previous snapshot."),
    "nadac_fell": ("package", "A package's NADAC per unit lower than in the previous snapshot."),
    "nadac_first_price": ("package", "A package with a NADAC for the first time."),
    "nadac_no_longer_priced": ("package", "A package that had a NADAC and no longer has one."),
    "medicaid_quarter_loaded": ("quarter", "A quarter of CMS State Drug Utilization Data loaded or refreshed."),
    "condition_link_added": ("ingredient and condition", "A MED-RT link from an ingredient to a condition added."),
    "condition_link_removed": ("ingredient and condition", "A MED-RT link from an ingredient to a condition removed."),
    "condition_link_renamed": ("ingredient and condition", "A MED-RT link whose condition or ingredient name changed."),
}

PACKAGE_CODES = {"new": "package_new", "reappeared": "package_reappeared", "discontinued": "package_no_longer_listed",
                 "excluded": "package_excluded", "removed": "package_removed", "package_changed": "package_changed",
                 "reactivated": "package_reactivated", "status_changed": "package_status_changed"}

# What every headline count counts: key: (unit, codes it adds up).
COUNT_DEFINITIONS = {
    "new_products": ("products", ("product_new",)),
    "new_packages": ("packages", ("package_new", "package_reappeared")),
    "no_longer_listed_products": ("products", ("product_no_longer_listed",)),
    "no_longer_listed_packages": ("packages", ("package_no_longer_listed", "package_excluded", "package_removed")),
    "returned_products": ("products", ("product_listed_again",)),
    "changed_products": ("products", ("product_changed",)),
    "changed_packages": ("packages", ("package_changed", "package_reactivated", "package_status_changed")),
    "filled_in_products": ("products", ("product_filled_in",)),
    "filled_in_packages": ("packages", ("package_filled_in",)),
    "labelers_renamed": ("labelers", ("labeler_renamed",)),
    "class_changes": ("product and class pairs", ("class_added", "class_removed")),
    "rxnorm_changes": ("package and RxCUI pairs", ("rxnorm_added", "rxnorm_removed")),
    "nadac_rises": ("packages", ("nadac_rose",)),
    "nadac_falls": ("packages", ("nadac_fell",)),
    "nadac_first_prices": ("packages", ("nadac_first_price",)),
    "nadac_prices_gone": ("packages", ("nadac_no_longer_priced",)),
    "medicaid_quarters": ("quarters", ("medicaid_quarter_loaded",)),
    "condition_links_added": ("ingredient and condition links", ("condition_link_added",)),
    "condition_links_removed": ("ingredient and condition links", ("condition_link_removed",)),
    "condition_links_renamed": ("ingredient and condition links", ("condition_link_renamed",)),
}
COUNT_KEYS = tuple(COUNT_DEFINITIONS)

BASELINE_DEFINITIONS = {
    "nadac_prices": "Packages priced in the first snapshot with NADAC loaded. Not counted as new prices.",
    "condition_links": "MED-RT links present when MED-RT was first loaded. Not counted as added links.",
}

# Source file families (sources.py), by the names a reader knows them.
SOURCE_NAMES = {
    "fda_ndc": "FDA NDC Directory", "fda_ndc_excluded": "FDA NDC Directory, excluded products",
    "fda_nsde": "FDA NSDE", "rxnorm": "NLM RxNorm, prescribable", "cms_nadac": "CMS NADAC",
    "cms_asp": "CMS ASP pricing files", "cms_mdrp": "CMS Medicaid Drug Rebate Program products",
    "cms_sdud": "CMS State Drug Utilization Data", "medrt": "NLM MED-RT",
    "mesh_desc": "NLM MeSH descriptors", "mesh_supp": "NLM MeSH supplementary concepts",
}

_TABLES = ("dim_product", "dim_package", "dim_labeler", "fact_package_change", "fact_package_snapshot",
           "fact_medicaid_utilisation")
_OPTIONAL = ("bridge_ingredient_condition",)
_REVISION_META = ("version", "revised_at", "revisions", "license", "credit")


class ChangesError(RuntimeError):
    pass


def _con(gold: Path) -> tuple[duckdb.DuckDBPyConnection, set[str]]:
    con = duckdb.connect()
    have = set()
    for t in _TABLES + _OPTIONAL:
        p = Path(gold) / f"{t}.parquet"
        if not p.exists():
            if t in _TABLES:
                raise ChangesError(f"gold table missing: {p}")
            continue
        con.sql(f"create view {t} as select * from read_parquet('{p}')")
        have.add(t)
    return con, have


def _rows(con, sql: str, params: list | None = None) -> list[dict]:
    rel = con.execute(sql, params or [])
    cols = [c[0] for c in rel.description]
    return [dict(zip(cols, r)) for r in rel.fetchall()]


def _diff(old: dict | None, new: dict, fields: tuple[str, ...]) -> list[dict]:
    if old is None:
        return []
    return [{"field": f, "from": old.get(f), "to": new.get(f)} for f in fields if old.get(f) != new.get(f)]


def _blank(v) -> bool:
    return v is None or v == ""


def only_filled_in(fields: list[dict]) -> bool:
    """True when every field went from blank to a value: the source filled a gap, nothing changed.

    On real data NSDE filled 607 blank billing units in the week to 2026-12-08 (463 EA, 114 ML,
    30 GM), which made that week's changed packages five times any other week's.
    """
    return bool(fields) and all(_blank(f["from"]) and not _blank(f["to"]) for f in fields)


def _event(cur: date, code: str, *key) -> dict:
    if code not in CHANGE_CODES:
        raise ChangesError(f"unknown change code {code}")
    return {"code": code, "event_id": f"{cur.isoformat()}:{code}:{'/'.join(str(k) for k in key)}"}


def _source_date(fields: tuple[str, ...], *versions: dict | None) -> dict:
    """The source's own date for a change: the first of ``fields`` set on any of ``versions``."""
    for f in fields:
        for v in versions:
            if v and v.get(f) is not None:
                return {"source_date": v[f], "source_date_field": f}
    return {"source_date": None, "source_date_field": None}


END_DATES = ("marketing_end_date",)
PACKAGE_END_DATES = ("marketing_end_date", "nsde_inactivation_date")
START_DATES = ("marketing_start_date",)


def snapshots(con) -> list[date]:
    """Every snapshot gold was built from, from the first one with FDA package files.

    A snapshot without new FDA files has no rows in fact_package_snapshot, but it can still load a
    Medicaid quarter or a MED-RT release, so the dates also come from those loads and from the
    observed starts and ends of the history tables (each one is a snapshot date by construction).
    """
    parts = ["select snapshot_date as d from fact_package_snapshot",
             "select source_snapshot_date from fact_medicaid_utilisation"]
    for t in ("dim_product", "dim_package", "dim_labeler"):
        parts += [f"select valid_from from {t} where history_source = 'observed'",
                  f"select valid_to from {t} where history_source = 'observed'"]
    if _has_table(con, "bridge_ingredient_condition"):
        parts += ["select valid_from from bridge_ingredient_condition", "select valid_to from bridge_ingredient_condition"]
    return [r[0] for r in con.sql(f"""
        with d as ({" union ".join(parts)})
        select distinct d from d
        where d is not null and d >= (select min(snapshot_date) from fact_package_snapshot)
        order by 1""").fetchall()]


def _has_table(con, name: str) -> bool:
    return bool(con.execute("select count(*) from duckdb_views() where view_name = ?", [name]).fetchone()[0])


def _package_date(con, on: date) -> date | None:
    """The newest snapshot at or before ``on`` that has FDA package rows (the package state then)."""
    return con.execute("select max(snapshot_date) from fact_package_snapshot where snapshot_date <= ?", [on]).fetchone()[0]


class _Lookup:
    """Product titles and page flags, from each product's latest version."""

    def __init__(self, con, with_pages: set[str], title_for):
        self.with_pages = with_pages
        self.titles: dict[str, tuple[str, str | None]] = {}
        # The labeler's name comes from dim_labeler: dim_product only carries the name it had when the
        # product last changed, so a renamed labeler would show its old name.
        for p11, prop, nonprop, form, labeler in con.sql("""
                with p as (select * from dim_product
                           qualify row_number() over (partition by ndc_product11 order by valid_from desc) = 1),
                     l as (select labeler_code, labeler_name from dim_labeler
                           qualify row_number() over (partition by labeler_code order by valid_from desc) = 1)
                select p.ndc_product11, p.proprietary_name, p.nonproprietary_name, p.dosage_form,
                       coalesce(l.labeler_name, p.labeler_name)
                from p left join l using (labeler_code)""").fetchall():
            self.titles[p11] = (title_for(prop, nonprop, form), labeler)
        self.package_product = dict(con.sql("""
                select ndc11, ndc_product11 from dim_package where ndc_product11 is not null
                qualify row_number() over (partition by ndc11 order by valid_from desc) = 1""").fetchall())

    def product(self, p11: str | None) -> dict:
        title, labeler = self.titles.get(p11, (None, None)) if p11 else (None, None)
        return {"ndc_product11": p11, "title": title, "labeler_name": labeler,
                "has_page": bool(p11) and p11 in self.with_pages}

    def package(self, ndc11: str, p11: str | None = None) -> dict:
        return {"ndc11": ndc11, **self.product(p11 or self.package_product.get(ndc11))}


def _versions(con, table: str, key: str, cur: date) -> dict[str, tuple[dict | None, dict]]:
    """For each key with a version starting at ``cur``: (the version it replaced or None, the new version)."""
    new = {r[key]: r for r in _rows(con, f"select * from {table} where valid_from = ?", [cur])}
    old = {r[key]: r for r in _rows(con, f"select * from {table} where valid_to = ?", [cur]) if r[key] in new}
    return {k: (old.get(k), v) for k, v in new.items()}


def _ended(con, table: str, key: str, cur: date) -> dict[str, dict]:
    """Each key's version that ended at ``cur`` (also those with no new version)."""
    return {r[key]: r for r in _rows(con, f"select * from {table} where valid_to = ?", [cur])}


def _products(con, lk: _Lookup, first: date, cur: date) -> dict:
    out = {"new": [], "no_longer_listed": [], "returned": [], "changed": [], "filled_in": []}
    codes = {"new": "product_new", "no_longer_listed": "product_no_longer_listed",
             "returned": "product_listed_again", "changed": "product_changed", "filled_in": "product_filled_in"}
    ever_before = {r[0] for r in con.execute(
        "select distinct ndc_product11 from dim_product where valid_from < ?", [cur]).fetchall()}
    versions = _versions(con, "dim_product", "ndc_product11", cur)
    for p11, (old, new) in sorted(versions.items()):
        item = lk.product(p11)
        if old is None:
            if p11 in ever_before:  # came back after a gap
                out["returned"].append({**item, **_event(cur, codes["returned"], p11), "fields": [],
                                        **_source_date(())})
            elif cur > first:
                out["new"].append({**item, **_event(cur, codes["new"], p11), "directory_status": new["directory_status"],
                                   **_source_date(START_DATES, new)})
            continue
        fields = _diff(old, new, PRODUCT_FIELDS)
        if not fields:
            continue
        was, now = old["directory_status"], new["directory_status"]
        bucket = ("no_longer_listed" if was == "listed" and now != "listed"
                  else "returned" if was != "listed" and now == "listed" else "changed")
        if bucket == "changed" and only_filled_in(fields):
            bucket = "filled_in"
        if bucket == "no_longer_listed" and now == "absent":
            # An absent product's other fields are empty, not changed.
            fields = [f for f in fields if f["field"] == "directory_status"]
        when = _source_date(END_DATES, new, old) if bucket == "no_longer_listed" else _source_date(())
        out[bucket].append({**item, **_event(cur, codes[bucket], p11), "fields": fields, **when})
    # A product that drops out of both FDA files has its listed version closed with no successor
    # (silver writes no "absent" row for products), so _versions() above never sees it.
    for p11, old in sorted(_ended(con, "dim_product", "ndc_product11", cur).items()):
        if p11 in versions or old["directory_status"] != "listed":
            continue
        out["no_longer_listed"].append({
            **lk.product(p11), **_event(cur, codes["no_longer_listed"], p11),
            "fields": [{"field": "directory_status", "from": "listed", "to": "absent"}],
            **_source_date(END_DATES, old)})
    out["no_longer_listed"].sort(key=lambda p: p["event_id"])
    return out


def _packages(con, lk: _Lookup, cur: date, skip_products: set[str]) -> tuple[dict, list, list, list]:
    """Package events, labeler renames, and class and RxNorm link changes for the week.

    Class links belong to products and RxNorm links to packages. A product that arrives, leaves
    or returns this week brings or takes its links with it, so those link rows are left out of
    ``classes`` and ``rxnorm``: they would only repeat the product or package line.
    """
    out = {"new": [], "no_longer_listed": [], "changed": [], "filled_in": []}
    labelers, classes, rxnorm, rxnorm_rows = [], [], [], []
    versions = _versions(con, "dim_package", "ndc11", cur)
    ended = _ended(con, "dim_package", "ndc11", cur)
    for r in _rows(con, """select * from fact_package_change where change_date = ?
                           order by change_type, ndc11, ndc_product11, labeler_code, from_value, to_value""", [cur]):
        t = r["change_type"]
        if t == "labeler_renamed":
            labelers.append({**_event(cur, "labeler_renamed", r["labeler_code"]), "labeler_code": r["labeler_code"],
                             "from": r["from_value"], "to": r["to_value"]})
        elif t in ("class_added", "class_removed"):
            if r["ndc_product11"] in skip_products:
                continue
            name = r["to_value"] or r["from_value"]
            classes.append({**lk.product(r["ndc_product11"]), **_event(cur, t, r["ndc_product11"], name),
                            "change_type": t, "class_name": name})
        elif t in ("rxcui_added", "rxcui_removed"):
            rxnorm_rows.append(r)
        else:
            old, new = versions.get(r["ndc11"], (None, None))
            old = old or ended.get(r["ndc11"])
            bucket = "new" if t in PACKAGE_NEW else "no_longer_listed" if t in PACKAGE_NO_LONGER_LISTED else "changed"
            # The status change is already in from_value/to_value; a new or no-longer-listed package's
            # other fields appear or empty, so only a changed package lists them.
            fields = ([f for f in _diff(old, new, PACKAGE_FIELDS) if f["field"] != "directory_status"]
                      if new and bucket == "changed" else [])
            code = PACKAGE_CODES[t]
            if t == "package_changed" and only_filled_in(fields):
                bucket, code = "filled_in", "package_filled_in"
            when = (_source_date(START_DATES, new) if bucket == "new"
                    else _source_date(PACKAGE_END_DATES, new, old) if bucket == "no_longer_listed"
                    else _source_date(()))
            out[bucket].append({**lk.package(r["ndc11"], r["ndc_product11"]), **_event(cur, code, r["ndc11"]),
                                "change_type": t, "from_value": r["from_value"], "to_value": r["to_value"],
                                "fields": fields, **when})
    moved = {x["ndc11"] for x in out["new"] + out["no_longer_listed"]}
    for r in rxnorm_rows:
        if r["ndc11"] in moved or lk.package_product.get(r["ndc11"]) in skip_products:
            continue
        code = "rxnorm_added" if r["change_type"] == "rxcui_added" else "rxnorm_removed"
        rxcui = r["to_value"] or r["from_value"]
        rxnorm.append({**lk.package(r["ndc11"]), **_event(cur, code, r["ndc11"], rxcui),
                       "change_type": r["change_type"], "rxcui": rxcui})
    return out, labelers, classes, rxnorm


def _nadac(con, lk: _Lookup, prev: date, cur: date) -> dict:
    # Prices are read from the package state in effect on each date. A week without new FDA
    # package files has no package state of its own, so its NADAC moves show in the next week
    # that has one (compared with the last state before it).
    prev, cur = _package_date(con, prev), _package_date(con, cur)
    if prev == cur:
        return {"first_load": False, "moves": [], "first_prices": [], "first_price_count": 0, "gone": []}
    rows = _rows(con, """
        with a as (select ndc11, nadac_per_unit p, nadac_pricing_unit u from fact_package_snapshot where snapshot_date = ?),
             b as (select ndc11, nadac_per_unit p, nadac_pricing_unit u, nadac_effective_date e
                   from fact_package_snapshot where snapshot_date = ?)
        select coalesce(a.ndc11, b.ndc11) as ndc11, a.p as was, b.p as now, coalesce(b.u, a.u) as pricing_unit,
               b.e as effective_date
        from a full join b using (ndc11)
        where a.p is distinct from b.p and (a.p is not null or b.p is not null)
        order by ndc11""", [prev, cur])
    moves, first, gone = [], [], []
    for r in rows:
        item = {**lk.package(r["ndc11"]), "from": r["was"], "to": r["now"], "pricing_unit": r["pricing_unit"],
                "effective_date": r["effective_date"], "source_date": r["effective_date"],
                "source_date_field": "nadac_effective_date" if r["effective_date"] is not None else None}
        if r["was"] is None:
            first.append({**_event(cur, "nadac_first_price", r["ndc11"]), **item})
        elif r["now"] is None:
            gone.append({**_event(cur, "nadac_no_longer_priced", r["ndc11"]), **item})
        else:
            pct = round(float((r["now"] - r["was"]) / r["was"] * 100), 2) if r["was"] else None
            code = "nadac_rose" if r["now"] > r["was"] else "nadac_fell"
            moves.append({**_event(cur, code, r["ndc11"]), **item, "change_pct": pct})
    moves.sort(key=lambda m: (-abs(m["change_pct"] or 0), m["ndc11"]))
    had_any = con.execute("select count(*) from fact_package_snapshot where snapshot_date = ? and nadac_per_unit is not null",
                          [prev]).fetchone()[0] > 0
    return {"first_load": not had_any and bool(first), "moves": moves,
            "first_prices": [] if not had_any else first, "first_price_count": len(first), "gone": gone}


def _medicaid(con, prev: date, cur: date) -> list[dict]:
    return [{**_event(cur, "medicaid_quarter_loaded", f"{y}Q{q}"),
             "year": y, "quarter": q, "label": f"{y} Q{q}", "rows": n, "source_snapshot_date": s}
            for y, q, n, s in con.execute("""
                select year, quarter, count(*), max(source_snapshot_date) from fact_medicaid_utilisation
                where source_snapshot_date > ? and source_snapshot_date <= ? and year is not null
                group by year, quarter order by year, quarter""", [prev, cur]).fetchall()]


def _conditions(con, have: set[str], cur: date) -> dict:
    empty = {"first_load": False, "added": [], "removed": [], "renamed": [], "added_count": 0}
    if "bridge_ingredient_condition" not in have:
        return empty
    key = "rxcui, relation, mesh_id"
    loaded_before = con.execute("select count(*) from bridge_ingredient_condition where valid_from < ?",
                                [cur]).fetchone()[0] > 0
    cols = "rxcui, ingredient_name, relation, mesh_id, condition_name, mesh_descriptor_id"
    # Added: a link starting this week whose key did not end this week (that is a rename). A link
    # that comes back after a gap ended earlier, so it counts as added again.
    added = _rows(con, f"""select {cols} from bridge_ingredient_condition b where valid_from = ?
                           and not exists (select 1 from bridge_ingredient_condition o
                                           where ({key}) = (b.rxcui, b.relation, b.mesh_id) and o.valid_to = ?)
                           order by {key}""", [cur, cur])
    removed = _rows(con, f"""select {cols} from bridge_ingredient_condition b where valid_to = ?
                             and not exists (select 1 from bridge_ingredient_condition n
                                             where ({key}) = (b.rxcui, b.relation, b.mesh_id) and n.valid_from = ?)
                             order by {key}""", [cur, cur])
    renamed = _rows(con, """select n.rxcui, n.relation, n.mesh_id, n.mesh_descriptor_id,
                                    o.condition_name as from_condition, n.condition_name as to_condition,
                                    o.ingredient_name as from_ingredient, n.ingredient_name as to_ingredient
                             from bridge_ingredient_condition n join bridge_ingredient_condition o
                               on (o.rxcui, o.relation, o.mesh_id) = (n.rxcui, n.relation, n.mesh_id)
                              and o.valid_to = ? and n.valid_from = ?
                             order by n.rxcui, n.relation, n.mesh_id""", [cur, cur])
    if not loaded_before:
        return {"first_load": bool(added), "added": [], "removed": [], "renamed": [], "added_count": len(added)}

    def tag(rows, code):
        return [{**_event(cur, code, r["rxcui"], r["relation"], r["mesh_id"]), **r} for r in rows]
    return {"first_load": False, "added": tag(added, "condition_link_added"),
            "removed": tag(removed, "condition_link_removed"),
            "renamed": tag(renamed, "condition_link_renamed"), "added_count": len(added)}


def _family_patterns() -> dict[str, list[str]]:
    from . import sources as source_files
    out: dict[str, list[str]] = {}
    for s in source_files.SOURCES:
        if s.pattern not in out.setdefault(s.family, []):
            out[s.family].append(s.pattern)
    return out


def _manifests(raw: Path | None, cur: date) -> list[tuple[date, dict]]:
    """Every raw snapshot's manifest files on or before ``cur``, newest first."""
    found = []
    if raw is None or not Path(raw).is_dir():
        return found
    for d in Path(raw).iterdir():
        try:
            when = date.fromisoformat(d.name)
        except ValueError:
            continue
        if when <= cur and (d / "manifest.json").is_file():
            found.append((when, json.loads((d / "manifest.json").read_text(encoding="utf-8")).get("files", {})))
    return sorted(found, key=lambda x: x[0], reverse=True)


def _sources(con, have: set[str], raw: Path | None, cur: date) -> list[dict]:
    """Each source as used for ``cur``: where its file came from, and its own as-of date or version."""
    patterns = _family_patterns()
    manifests = _manifests(raw, cur)
    nadac = con.execute("select max(nadac_effective_date) from fact_package_snapshot where snapshot_date = ?",
                        [cur]).fetchone()[0]
    sdud = con.execute("""select max(year * 10 + quarter) from fact_medicaid_utilisation
                          where source_snapshot_date <= ? and year is not null""", [cur]).fetchone()[0]
    medrt = (con.execute("""select max(medrt_version) from bridge_ingredient_condition
                            where valid_from <= ? and (valid_to is null or valid_to > ?)""", [cur, cur]).fetchone()[0]
             if "bridge_ingredient_condition" in have else None)
    as_of = {"cms_nadac": (nadac, "latest NADAC effective date in this snapshot"),
             "cms_sdud": (f"{sdud // 10} Q{sdud % 10}" if sdud else None, "latest quarter loaded"),
             "medrt": (medrt, "MED-RT version")}
    out = []
    for family, name in SOURCE_NAMES.items():
        entry = {"family": family, "name": name, "fetched_in_snapshot": None, "files": [],
                 "last_modified": None, "retrieved_at": None, "as_of": None, "as_of_meaning": None}
        for when, files in manifests:
            hits = sorted(n for n in files
                          if any(fnmatch.fnmatch(n.lower(), p.lower()) for p in patterns.get(family, [])))
            if not hits:
                continue
            meta = [files[h] or {} for h in hits]
            entry.update(fetched_in_snapshot=when, files=hits,
                         last_modified=max((m["last_modified"] for m in meta if m.get("last_modified")), default=None),
                         retrieved_at=max((m["retrieved_at"] for m in meta if m.get("retrieved_at")), default=None))
            m = re.search(r"_(\d{2})(\d{2})(\d{4})", hits[0]) if family == "rxnorm" else None
            if m:
                entry.update(as_of=f"{m[3]}-{m[1]}-{m[2]}", as_of_meaning="RxNorm release date in the file name")
            break
        value, meaning = as_of.get(family, (None, None))
        if value is not None:
            entry.update(as_of=value, as_of_meaning=meaning)
        if entry["fetched_in_snapshot"] or entry["as_of"]:
            out.append(entry)
    return out


def week(con, have: set[str], lk: _Lookup, first: date, prev: date, cur: date, raw: Path | None = None) -> dict:
    products = _products(con, lk, first, cur)
    skip = {p["ndc_product11"] for k in ("new", "no_longer_listed", "returned") for p in products[k]}
    packages, labelers, classes, rxnorm = _packages(con, lk, cur, skip)
    nadac = _nadac(con, lk, prev, cur)
    medicaid = _medicaid(con, prev, cur)
    conditions = _conditions(con, have, cur)
    baseline = {}
    if nadac["first_load"]:
        baseline["nadac_prices"] = nadac["first_price_count"]
    if conditions["first_load"]:
        baseline["condition_links"] = conditions["added_count"]
    counts = {
        "new_products": len(products["new"]),
        "new_packages": len(packages["new"]),
        "no_longer_listed_products": len(products["no_longer_listed"]),
        "no_longer_listed_packages": len(packages["no_longer_listed"]),
        "returned_products": len(products["returned"]),
        "changed_products": len(products["changed"]),
        "changed_packages": len(packages["changed"]),
        "filled_in_products": len(products["filled_in"]),
        "filled_in_packages": len(packages["filled_in"]),
        "labelers_renamed": len(labelers),
        "class_changes": len(classes),
        "rxnorm_changes": len(rxnorm),
        "nadac_rises": sum(1 for m in nadac["moves"] if m["code"] == "nadac_rose"),
        "nadac_falls": sum(1 for m in nadac["moves"] if m["code"] == "nadac_fell"),
        "nadac_first_prices": 0 if nadac["first_load"] else nadac["first_price_count"],
        "nadac_prices_gone": len(nadac["gone"]),
        "medicaid_quarters": len(medicaid),
        "condition_links_added": 0 if conditions["first_load"] else conditions["added_count"],
        "condition_links_removed": len(conditions["removed"]),
        "condition_links_renamed": len(conditions["renamed"]),
    }
    assert tuple(counts) == COUNT_KEYS
    return {
        "format_version": CHANGES_FORMAT_VERSION,
        "snapshot_date": cur,
        "previous_snapshot_date": prev,
        "sources": _sources(con, have, raw, cur),
        "counts": counts,
        "baseline": baseline,
        "products": products,
        "packages": packages,
        "labelers_renamed": labelers,
        "classes": classes,
        "rxnorm": rxnorm,
        "nadac": {k: v for k, v in nadac.items() if k != "first_price_count"},
        "medicaid_quarters": medicaid,
        "conditions": {k: v for k, v in conditions.items() if k != "added_count"},
    }


def _jsonable(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    raise TypeError(f"not JSON serialisable: {type(v).__name__}")


def _plain(obj):
    """``obj`` as it reads back from the written JSON file."""
    return json.loads(json.dumps(obj, default=_jsonable))


def load_previous(folder: Path | None) -> dict:
    """A previous export's weeks and kept revision files; empty when there is none."""
    out = {"weeks": {}, "revision_files": {}}
    base = Path(folder) / "changes" if folder else None
    if base is None or not base.is_dir():
        return out
    for p in base.glob("*.json"):
        if p.name != "index.json":
            out["weeks"][p.stem] = json.loads(p.read_text(encoding="utf-8"))
    if (base / "revisions").is_dir():
        for p in (base / "revisions").glob("*.json"):
            out["revision_files"][p.name] = json.loads(p.read_text(encoding="utf-8"))
    return out


def _strip(d: dict) -> dict:
    return {k: v for k, v in d.items() if k not in _REVISION_META}


def revise(w: dict, prior: dict | None, exported_snapshot: date, reason: str | None, now: str) -> tuple[dict, dict]:
    """The week with its version and revision history, and any earlier file to keep (name: body)."""
    plain = _plain(w)
    if prior is None:
        return {**plain, "version": 1, "revised_at": None, "revisions": []}, {}
    history = {"version": prior.get("version", 1), "revised_at": prior.get("revised_at"),
               "revisions": prior.get("revisions", [])}
    plain = _keep_medicaid_loads(plain, prior)
    if _strip(plain) == _strip(prior):
        return {**plain, **history}, {}
    before = prior.get("counts", {})
    changed = {k: [before.get(k), v] for k, v in plain["counts"].items() if before.get(k) != v}
    kept = f"{plain['snapshot_date']}.v{history['version']}.json"
    auto = (f"Rebuilt in the export of snapshot {exported_snapshot.isoformat()}; "
            + (f"{len(changed)} counts changed." if changed else "details changed, counts unchanged."))
    entry = {"version": history["version"], "file": f"changes/revisions/{kept}", "replaced_at": now,
             "replaced_in_export_of": exported_snapshot.isoformat(), "reason": reason or auto,
             "counts_changed": changed}
    return ({**plain, "version": history["version"] + 1, "revised_at": now,
             "revisions": history["revisions"] + [entry]}, {kept: prior})


def _keep_medicaid_loads(w: dict, prior: dict) -> dict:
    """Keep the Medicaid quarter loads a week was first published with.

    Gold keeps only the latest load of each quarter, so when CMS refreshes a quarter the week that
    first loaded it would lose that line on a rebuild and read as a revision. Until gold keeps
    every load, the published line is carried forward from the previous export instead.
    """
    have = {q["event_id"] for q in w.get("medicaid_quarters", [])}
    kept = [q for q in prior.get("medicaid_quarters", []) if q.get("event_id") not in have]
    if not kept:
        return w
    quarters = sorted(w["medicaid_quarters"] + kept, key=lambda q: (q["year"], q["quarter"]))
    return {**w, "medicaid_quarters": quarters, "counts": {**w["counts"], "medicaid_quarters": len(quarters)}}


def definitions() -> dict:
    """The change codes and what every count counts, for the methods page and agents."""
    return {
        "change_codes": {c: {"unit": u, "meaning": m} for c, (u, m) in CHANGE_CODES.items()},
        "count_definitions": {k: {"unit": u, "codes": list(codes)} for k, (u, codes) in COUNT_DEFINITIONS.items()},
        "baseline_definitions": dict(BASELINE_DEFINITIONS),
    }


def export_changes(gold: Path, out: Path, with_pages: set[str], write, title_for, extra: dict,
                   raw: Path | None = None, previous: dict | None = None, revision_reason: str | None = None,
                   now: str | None = None) -> dict:
    """Write changes/<date>.json for every week and changes/index.json. Returns the index.

    ``previous`` is :func:`load_previous` of the last export. A week that differs from it is
    marked revised, and its earlier file is kept under changes/revisions/.
    """
    con, have = _con(gold)
    # The site's snapshot is the newest one with FDA package files; a later snapshot without them
    # waits for the next export that has them, so the report never runs ahead of the drug pages.
    newest = _package_date(con, date.max)
    snaps = [d for d in snapshots(con) if d <= newest]
    lk = _Lookup(con, with_pages, title_for)
    previous = previous or {"weeks": {}, "revision_files": {}}
    now = now or datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    for name, body in sorted(previous["revision_files"].items()):
        write(Path(out) / "changes" / "revisions" / name, body)
    weeks = []
    for prev, cur in pairwise(snaps):
        w = week(con, have, lk, snaps[0], prev, cur, raw)
        w, kept = revise({**w, **extra}, previous["weeks"].get(cur.isoformat()), snaps[-1], revision_reason, now)
        for name, body in kept.items():
            write(Path(out) / "changes" / "revisions" / name, body)
        write(Path(out) / "changes" / f"{cur.isoformat()}.json", w)
        weeks.append({k: w[k] for k in ("snapshot_date", "previous_snapshot_date", "counts", "baseline",
                                        "version", "revised_at")})
    weeks.reverse()
    index = {"format_version": CHANGES_FORMAT_VERSION, "first_snapshot_date": snaps[0] if snaps else None,
             "weeks": weeks, "count_keys": list(COUNT_KEYS), **definitions(), **extra}
    write(Path(out) / "changes" / "index.json", index)
    return index


def summary(gold: Path, week_ending: date | None = None, title_for=None, with_pages: set[str] | None = None):
    """Each week's counts, newest first, or one week's full report. Writes nothing.

    Without the site export there is no page list, so ``has_page`` is false throughout.
    """
    if title_for is None:
        from .site import title_for
    con, have = _con(gold)
    raw = Path(gold).parent / "raw"
    snaps = snapshots(con)
    lk = _Lookup(con, with_pages or set(), title_for)
    pairs = list(pairwise(snaps))
    if week_ending is not None:
        pair = next((p for p in pairs if p[1] == week_ending), None)
        if pair is None:
            raise ChangesError(f"no week ends on {week_ending}; weeks end on {[p[1].isoformat() for p in pairs]}")
        return week(con, have, lk, snaps[0], *pair, raw=raw)
    out = []
    for prev, cur in reversed(pairs):
        w = week(con, have, lk, snaps[0], prev, cur)
        out.append({"snapshot_date": cur, "previous_snapshot_date": prev, "counts": w["counts"],
                    "baseline": w["baseline"]})
    return out
