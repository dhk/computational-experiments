"""Weekly change report: what is new, changed or obsoleted between consecutive snapshots.

Reads gold Parquet only, like the rest of the site export. Gold keeps full SCD2
history, so every week since the first snapshot can be rebuilt from the latest
gold alone; the report is rewritten whole on every export and is deterministic.

One file per snapshot after the first, ``changes/<snapshot_date>.json``, plus
``changes/index.json`` listing every week with its counts, newest first.

What a week holds (``prev`` is the snapshot before ``cur``):

- Products (dim_product): new products, products whose directory status left
  ``listed`` (obsoleted) or came back to it, and changes to any other tracked field.
- Packages (fact_package_change, the published change log): new, reappeared,
  obsoleted (discontinued, excluded, removed) and changed, each with the tracked
  fields that differ between the two dim_package versions.
- Labelers renamed, pharmacologic classes added or removed, RxNorm links added or removed
  (fact_package_change).
- NADAC: each package's price in ``prev`` against ``cur`` (fact_package_snapshot):
  rises, falls, first prices and prices no longer reported.
- Medicaid: the quarters loaded or refreshed in the week (fact_medicaid_utilisation's
  ``source_snapshot_date``). Gold keeps only the latest load, so a refreshed
  quarter cannot be told apart from a new one.
- Conditions (bridge_ingredient_condition, MED-RT with its MeSH descriptor):
  links added, removed or renamed. The week a source is first loaded, its links
  are counted but not listed (``first_load``), because "new" would only mean "we
  started reading it".

The first snapshot has no week: there is nothing to compare it with.
"""

from __future__ import annotations

from datetime import date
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
PACKAGE_OBSOLETED = ("discontinued", "excluded", "removed")
PACKAGE_CHANGED = ("package_changed", "reactivated", "status_changed")

_TABLES = ("dim_product", "dim_package", "dim_labeler", "fact_package_change", "fact_package_snapshot",
           "fact_medicaid_utilisation")
_OPTIONAL = ("bridge_ingredient_condition",)

COUNT_KEYS = ("new_products", "new_packages", "obsoleted_products", "obsoleted_packages",
              "returned_products", "changed_products", "changed_packages", "filled_in_products",
              "filled_in_packages", "labelers_renamed", "class_changes",
              "rxnorm_changes", "nadac_rises", "nadac_falls", "nadac_first_prices", "nadac_prices_gone",
              "medicaid_quarters", "condition_links_added", "condition_links_removed",
              "condition_links_renamed")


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


def snapshots(con) -> list[date]:
    return [r[0] for r in con.sql("select distinct snapshot_date from fact_package_snapshot order by 1").fetchall()]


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


def _products(con, lk: _Lookup, first: date, cur: date) -> dict:
    out = {"new": [], "obsoleted": [], "returned": [], "changed": [], "filled_in": []}
    ever_before = {r[0] for r in con.execute(
        "select distinct ndc_product11 from dim_product where valid_from < ?", [cur]).fetchall()}
    for p11, (old, new) in sorted(_versions(con, "dim_product", "ndc_product11", cur).items()):
        item = lk.product(p11)
        if old is None:
            if p11 in ever_before:  # came back after a gap
                out["returned"].append({**item, "fields": []})
            elif cur > first:
                out["new"].append({**item, "directory_status": new["directory_status"]})
            continue
        fields = _diff(old, new, PRODUCT_FIELDS)
        if not fields:
            continue
        was, now = old["directory_status"], new["directory_status"]
        bucket = ("obsoleted" if was == "listed" and now != "listed"
                  else "returned" if was != "listed" and now == "listed" else "changed")
        if bucket == "changed" and only_filled_in(fields):
            bucket = "filled_in"
        if bucket == "obsoleted" and now == "absent":
            # An absent product's other fields are empty, not changed.
            fields = [f for f in fields if f["field"] == "directory_status"]
        out[bucket].append({**item, "fields": fields})
    return out


def _packages(con, lk: _Lookup, cur: date, skip_products: set[str]) -> tuple[dict, list, list, list]:
    """Package events, labeler renames, and class and RxNorm link changes for the week.

    Class links belong to products and RxNorm links to packages. A product that arrives, leaves
    or returns this week brings or takes its links with it, so those link rows are left out of
    ``classes`` and ``rxnorm``: they would only repeat the product or package line.
    """
    out = {"new": [], "obsoleted": [], "changed": [], "filled_in": []}
    labelers, classes, rxnorm, rxnorm_rows = [], [], [], []
    versions = _versions(con, "dim_package", "ndc11", cur)
    for r in _rows(con, """select * from fact_package_change where change_date = ?
                           order by change_type, ndc11, ndc_product11, labeler_code, from_value, to_value""", [cur]):
        t = r["change_type"]
        if t == "labeler_renamed":
            labelers.append({"labeler_code": r["labeler_code"], "from": r["from_value"], "to": r["to_value"]})
        elif t in ("class_added", "class_removed"):
            if r["ndc_product11"] in skip_products:
                continue
            classes.append({**lk.product(r["ndc_product11"]), "change_type": t,
                            "class_name": r["to_value"] or r["from_value"]})
        elif t in ("rxcui_added", "rxcui_removed"):
            rxnorm_rows.append(r)
        else:
            old, new = versions.get(r["ndc11"], (None, None))
            bucket = "new" if t in PACKAGE_NEW else "obsoleted" if t in PACKAGE_OBSOLETED else "changed"
            # The status change is already in from_value/to_value; a new or obsoleted package's
            # other fields appear or empty, so only a changed package lists them.
            fields = ([f for f in _diff(old, new, PACKAGE_FIELDS) if f["field"] != "directory_status"]
                      if new and bucket == "changed" else [])
            if t == "package_changed" and only_filled_in(fields):
                bucket = "filled_in"
            item = {**lk.package(r["ndc11"], r["ndc_product11"]), "change_type": t,
                    "from_value": r["from_value"], "to_value": r["to_value"], "fields": fields}
            out[bucket].append(item)
    moved = {x["ndc11"] for x in out["new"] + out["obsoleted"]}
    for r in rxnorm_rows:
        if r["ndc11"] in moved or lk.package_product.get(r["ndc11"]) in skip_products:
            continue
        rxnorm.append({**lk.package(r["ndc11"]), "change_type": r["change_type"],
                       "rxcui": r["to_value"] or r["from_value"]})
    return out, labelers, classes, rxnorm


def _nadac(con, lk: _Lookup, prev: date, cur: date) -> dict:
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
                "effective_date": r["effective_date"]}
        if r["was"] is None:
            first.append(item)
        elif r["now"] is None:
            gone.append(item)
        else:
            item["change_pct"] = round(float((r["now"] - r["was"]) / r["was"] * 100), 2) if r["was"] else None
            moves.append(item)
    moves.sort(key=lambda m: (-abs(m["change_pct"] or 0), m["ndc11"]))
    had_any = con.execute("select count(*) from fact_package_snapshot where snapshot_date = ? and nadac_per_unit is not null",
                          [prev]).fetchone()[0] > 0
    return {"first_load": not had_any and bool(first), "moves": moves,
            "first_prices": [] if not had_any else first, "first_price_count": len(first), "gone": gone}


def _medicaid(con, prev: date, cur: date) -> list[dict]:
    return [{"year": y, "quarter": q, "label": f"{y} Q{q}", "rows": n, "source_snapshot_date": s}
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
    added = _rows(con, f"""select {cols} from bridge_ingredient_condition b where valid_from = ?
                           and not exists (select 1 from bridge_ingredient_condition o
                                           where ({key}) = (b.rxcui, b.relation, b.mesh_id) and o.valid_from < ?)
                           order by {key}""", [cur, cur])
    removed = _rows(con, f"""select {cols} from bridge_ingredient_condition b where valid_to = ?
                             and not exists (select 1 from bridge_ingredient_condition n
                                             where ({key}) = (b.rxcui, b.relation, b.mesh_id) and n.valid_from = ?)
                             order by {key}""", [cur, cur])
    renamed = _rows(con, f"""select n.rxcui, n.relation, n.mesh_id, n.mesh_descriptor_id,
                                    o.condition_name as from_condition, n.condition_name as to_condition,
                                    o.ingredient_name as from_ingredient, n.ingredient_name as to_ingredient
                             from bridge_ingredient_condition n join bridge_ingredient_condition o
                               on (o.rxcui, o.relation, o.mesh_id) = (n.rxcui, n.relation, n.mesh_id)
                              and o.valid_to = ? and n.valid_from = ?
                             order by n.rxcui, n.relation, n.mesh_id""", [cur, cur])
    if not loaded_before:
        return {"first_load": bool(added), "added": [], "removed": [], "renamed": [], "added_count": len(added)}
    return {"first_load": False, "added": added, "removed": removed, "renamed": renamed, "added_count": len(added)}


def week(con, have: set[str], lk: _Lookup, first: date, prev: date, cur: date) -> dict:
    products = _products(con, lk, first, cur)
    skip = {p["ndc_product11"] for k in ("new", "obsoleted", "returned") for p in products[k]}
    packages, labelers, classes, rxnorm = _packages(con, lk, cur, skip)
    nadac = _nadac(con, lk, prev, cur)
    medicaid = _medicaid(con, prev, cur)
    conditions = _conditions(con, have, cur)
    counts = {
        "new_products": len(products["new"]),
        "new_packages": len(packages["new"]),
        "obsoleted_products": len(products["obsoleted"]),
        "obsoleted_packages": len(packages["obsoleted"]),
        "returned_products": len(products["returned"]),
        "changed_products": len(products["changed"]),
        "changed_packages": len(packages["changed"]),
        "filled_in_products": len(products["filled_in"]),
        "filled_in_packages": len(packages["filled_in"]),
        "labelers_renamed": len(labelers),
        "class_changes": len(classes),
        "rxnorm_changes": len(rxnorm),
        "nadac_rises": sum(1 for m in nadac["moves"] if (m["change_pct"] or 0) > 0),
        "nadac_falls": sum(1 for m in nadac["moves"] if (m["change_pct"] or 0) < 0),
        "nadac_first_prices": nadac["first_price_count"],
        "nadac_prices_gone": len(nadac["gone"]),
        "medicaid_quarters": len(medicaid),
        "condition_links_added": conditions["added_count"],
        "condition_links_removed": len(conditions["removed"]),
        "condition_links_renamed": len(conditions["renamed"]),
    }
    assert tuple(counts) == COUNT_KEYS
    return {
        "format_version": CHANGES_FORMAT_VERSION,
        "snapshot_date": cur,
        "previous_snapshot_date": prev,
        "counts": counts,
        "products": products,
        "packages": packages,
        "labelers_renamed": labelers,
        "classes": classes,
        "rxnorm": rxnorm,
        "nadac": {k: v for k, v in nadac.items() if k != "first_price_count"},
        "medicaid_quarters": medicaid,
        "conditions": {k: v for k, v in conditions.items() if k != "added_count"},
    }


def export_changes(gold: Path, out: Path, with_pages: set[str], write, title_for, extra: dict) -> dict:
    """Write changes/<date>.json for every week and changes/index.json. Returns the index."""
    con, have = _con(gold)
    snaps = snapshots(con)
    lk = _Lookup(con, with_pages, title_for)
    weeks = []
    for prev, cur in pairwise(snaps):
        w = week(con, have, lk, snaps[0], prev, cur)
        write(Path(out) / "changes" / f"{cur.isoformat()}.json", {**w, **extra})
        weeks.append({"snapshot_date": cur, "previous_snapshot_date": prev, "counts": w["counts"]})
    weeks.reverse()
    index = {"format_version": CHANGES_FORMAT_VERSION, "first_snapshot_date": snaps[0] if snaps else None,
             "weeks": weeks, "count_keys": list(COUNT_KEYS), **extra}
    write(Path(out) / "changes" / "index.json", index)
    return index


def summary(gold: Path, week_ending: date | None = None, title_for=None, with_pages: set[str] | None = None):
    """Each week's counts, newest first, or one week's full report. Writes nothing.

    Without the site export there is no page list, so ``has_page`` is false throughout.
    """
    if title_for is None:
        from .site import title_for
    con, have = _con(gold)
    snaps = snapshots(con)
    lk = _Lookup(con, with_pages or set(), title_for)
    pairs = list(pairwise(snaps))
    if week_ending is not None:
        pair = next((p for p in pairs if p[1] == week_ending), None)
        if pair is None:
            raise ChangesError(f"no week ends on {week_ending}; weeks end on {[p[1].isoformat() for p in pairs]}")
        return week(con, have, lk, snaps[0], *pair)
    return [{"snapshot_date": cur, "previous_snapshot_date": prev,
             "counts": week(con, have, lk, snaps[0], prev, cur)["counts"]}
            for prev, cur in reversed(pairs)]
