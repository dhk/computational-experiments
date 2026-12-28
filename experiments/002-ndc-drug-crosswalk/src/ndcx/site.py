"""Site export: static JSON for the public drug information site (brief 003, PR #105).

Reads gold Parquet only (never bronze or silver) and writes a folder of JSON that
the site repository (github.com/dhk/drugs) renders into pages, Markdown twins and
chart JSON. Everything a page shows comes from these files, so page, Markdown and
JSON agree by construction, and the site's tests check that they do.

Rules from the brief, section "Data rules":

- Pages: one per product (9-digit product NDC) with a NADAC price or Medicaid use.
  Every package is still in the search index.
- Medicaid by state: national totals excluded; parts summed across packages and
  utilisation types; any suppressed part makes the cell partial (a lower bound),
  all parts suppressed makes it hidden. A missing value is null with a status,
  never 0.
- Change from the quarter before: only when both quarters are complete.
- Part B comparison: not exported until the unit conversion is checked on real
  rows (brief rule 4).
- Page dates: each product page carries ``content_hash`` (its data, without the snapshot
  date, format version, licence and credit) and ``last_changed``, the snapshot in which that
  hash last changed. A page whose data is the same as in the previous export keeps that
  export's date, so a weekly rebuild never makes an unchanged page look new.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
from datetime import date, datetime
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

import duckdb

from . import bigquery, changes

log = logging.getLogger("ndcx")

FORMAT_VERSION = 1
QUARTERS_SHOWN = 4

LICENSE = "CC BY 4.0"
CREDIT = ("Dave Holmes-Kinsella (github.com/dhk/computational-experiments), from U.S. Food and Drug "
          "Administration, National Library of Medicine and Centers for Medicare & Medicaid Services public "
          "data. This product uses publicly available data courtesy of the U.S. National Library of Medicine "
          "(NLM); NLM does not endorse it. Not endorsed by FDA or CMS. An NDC listing does not denote FDA "
          "approval or coverage.")

STATE_NAMES = {
    "AK": "Alaska", "AL": "Alabama", "AR": "Arkansas", "AZ": "Arizona", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DC": "District of Columbia", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "IA": "Iowa", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "MA": "Massachusetts", "MD": "Maryland", "ME": "Maine",
    "MI": "Michigan", "MN": "Minnesota", "MO": "Missouri", "MS": "Mississippi", "MT": "Montana",
    "NC": "North Carolina", "ND": "North Dakota", "NE": "Nebraska", "NH": "New Hampshire", "NJ": "New Jersey",
    "NM": "New Mexico", "NV": "Nevada", "NY": "New York", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "PR": "Puerto Rico", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VA": "Virginia",
    "VI": "U.S. Virgin Islands", "VT": "Vermont", "WA": "Washington", "WI": "Wisconsin",
    "WV": "West Virginia", "WY": "Wyoming",
}

_GOLD_NEEDED = ("ndc_wide", "fact_nadac_price", "fact_medicaid_utilisation", "fact_package_snapshot")


class SiteExportError(RuntimeError):
    pass


def _jsonable(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def _write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                               default=_jsonable) + "\n", encoding="utf-8")


def _split(s: str | None) -> list[str]:
    return [x.strip() for x in s.split(";") if x.strip()] if s else []


def hyphenate_product(p11: str) -> str:
    return f"{p11[:5]}-{p11[5:]}"


def title_for(proprietary: str | None, nonproprietary: str | None, form: str | None) -> str:
    name = proprietary or nonproprietary or "Unnamed product"
    return f"{name} {form.lower()}" if form else name


def name_key(text: str) -> str | None:
    """Shard key for the name index: the first two letters or digits, lower case."""
    s = re.sub(r"[^a-z0-9]", "", text.lower())
    return s[:2] if len(s) >= 2 else None


def _con(gold: Path) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    for t in _GOLD_NEEDED:
        p = gold / f"{t}.parquet"
        if not p.exists():
            raise SiteExportError(f"gold table missing: {p}")
        con.sql(f"create view {t} as select * from read_parquet('{p}')")
    return con


def snapshot_of(con) -> date:
    d = con.sql("select max(snapshot_date) from fact_package_snapshot").fetchone()[0]
    if d is None:
        raise SiteExportError("gold has no snapshot")
    return d


def quarters_shown(con, n: int = QUARTERS_SHOWN) -> list[tuple[int, int]]:
    rows = con.sql("""select distinct year, quarter from fact_medicaid_utilisation
                      where not coalesce(is_national_total, false) and year is not null and quarter is not null
                      order by year desc, quarter desc""").fetchall()
    return sorted(rows[:n])


def quarter_label(y: int, q: int) -> str:
    return f"{y} Q{q}"


def medicaid_cells(con, quarters: list[tuple[int, int]]) -> dict[str, dict[str, dict[tuple[int, int], dict]]]:
    """Per product, per state, per quarter: summed prescriptions with a status.

    status: reported (every part reported), partial (some part hidden by CMS: the value
    is a lower bound), hidden (every part hidden: value null).
    """
    if not quarters:
        return {}
    qlist = ", ".join(f"({y}, {q})" for y, q in quarters)
    rows = con.sql(f"""
        select w.ndc_product11, m.state, m.year, m.quarter,
               count(*) as parts,
               count(*) filter (where m.suppressed or m.number_of_prescriptions is null) as hidden_parts,
               sum(m.number_of_prescriptions) filter (where not m.suppressed) as reported
        from fact_medicaid_utilisation m join ndc_wide w using (ndc11)
        where not coalesce(m.is_national_total, false) and (m.year, m.quarter) in ({qlist})
          and w.ndc_product11 is not null
        group by all""").fetchall()
    out: dict = {}
    for p11, state, y, q, parts, hidden, reported in rows:
        if hidden == 0:
            cell = {"prescriptions": int(reported), "status": "reported"}
        elif hidden < parts:
            cell = {"prescriptions": int(reported or 0), "status": "partial"}
        else:
            cell = {"prescriptions": None, "status": "hidden"}
        out.setdefault(p11, {}).setdefault(state, {})[(y, q)] = cell
    return out


def states_block(cells: dict[str, dict[tuple[int, int], dict]] | None,
                 quarters: list[tuple[int, int]]) -> dict:
    """Rows for every state with a row in any shown quarter; a quarter it lacks is no_row.

    States with no row in any shown quarter are left out to keep the export small; meta.json
    lists every state, and the site shows the missing ones as "No row".
    """
    rows, changes = [], []
    for state in sorted(cells or {}, key=lambda s: STATE_NAMES.get(s, s)):
        by_q = cells[state]
        name = STATE_NAMES.get(state, state)
        for y, q in quarters:
            c = by_q.get((y, q), {"prescriptions": None, "status": "no_row"})
            rows.append({"state": name, "state_code": state, "year": y, "quarter": q,
                         "quarter_label": quarter_label(y, q), **c})
        for (py, pq_), (y, q) in pairwise(quarters):
            a, b = by_q.get((py, pq_)), by_q.get((y, q))
            consecutive = (y * 4 + q) - (py * 4 + pq_) == 1
            if consecutive and a and b and a["status"] == b["status"] == "reported" and a["prescriptions"] > 0:
                pct = round((b["prescriptions"] - a["prescriptions"]) / a["prescriptions"] * 100, 1)
                ch = {"change_pct": pct, "status": "computed"}
            else:
                ch = {"change_pct": None, "status": "not_computable"}
            changes.append({"state": name, "state_code": state, "year": y, "quarter": q,
                            "quarter_label": quarter_label(y, q), **ch})
    return {
        "unit": "prescriptions per state per quarter, all packages of this product",
        "source": "CMS State Drug Utilization Data",
        "quarters": [quarter_label(y, q) for y, q in quarters],
        "caveats": [
            "CMS hides counts under 11. Hidden is not zero, and a partly hidden total is a lower bound.",
            "National totals are excluded.",
            "No enrollment counts: do not compare states per person.",
        ],
        "rows": rows,
        "changes": changes,
    }


# Keys that are the same for every page or say when the page was built, not what it holds.
_UNHASHED = ("format_version", "snapshot_date", "last_changed", "content_hash", "license", "credit")


def content_hash(product: dict) -> str:
    """sha256 of a product page's data, serialised as the export writes it.

    Works on a product built in memory (dates, Decimals) and on one read back from a file,
    which give the same text.
    """
    body = {k: v for k, v in product.items() if k not in _UNHASHED}
    text = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=_jsonable)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def prior_page_dates(previous: Path | None, snap: date) -> dict[str, tuple[str, date]]:
    """Each product page's (content_hash, last_changed) in an earlier export, keyed by product NDC.

    An export from before page dates had no ``content_hash`` or ``last_changed``: the hash is
    worked out from the file and the date is that export's snapshot, the earliest date known.
    An export of a later snapshot than ``snap`` gives nothing, since dates can't be carried back.
    """
    if previous is None or not (Path(previous) / "meta.json").exists():
        return {}
    prev_snap = date.fromisoformat(json.loads((Path(previous) / "meta.json").read_text())["snapshot_date"])
    if prev_snap > snap:
        return {}
    out = {}
    for f in sorted((Path(previous) / "products").glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        when = date.fromisoformat(d.get("last_changed") or d["snapshot_date"])
        out[d["ndc_product11"]] = (d.get("content_hash") or content_hash(d), min(when, snap))
    return out


def schema_document() -> dict:
    """Gold's tables, columns and views as BigQuery holds them, for the site's access page.

    Read from the checked-in definitions (bigquery/schemas/gold.json, generated from columns.py),
    so the page changes only when the dataset's own definitions do.
    """
    gold = json.loads((bigquery.SCHEMA_DIR / "gold.json").read_text())
    return {
        "project": bigquery.DEFAULT_PROJECT,
        "datasets": {"gold": bigquery.DATASETS["gold"], "silver": bigquery.DATASETS["silver"]},
        "dataset_descriptions": {"gold": bigquery.DATASET_DESCRIPTIONS["gold"],
                                 "silver": bigquery.DATASET_DESCRIPTIONS["silver"]},
        "tables": [{"name": t, "description": d["description"], "fields": d["fields"]} for t, d in sorted(gold.items())],
        "views": [{"name": v, "source": src, "description": bigquery.view_description(v),
                   "columns": [c["name"] for c in bigquery.view_columns(v, gold)]}
                  for v, src in sorted(bigquery.CURRENT_VIEWS.items())],
    }


def previous_export(out: Path, snap: date) -> Path | None:
    """The export a rebuild is compared with: ``out`` itself, else the newest earlier dated sibling."""
    out = Path(out)
    if (out / "meta.json").exists():
        return out
    earlier = []
    for d in out.parent.iterdir() if out.parent.is_dir() else []:
        try:
            when = date.fromisoformat(d.name)
        except ValueError:
            continue
        if when < snap and (d / "meta.json").exists():
            earlier.append((when, d))
    return max(earlier)[1] if earlier else None


def _snapshot_of_export(export: Path | None) -> str | None:
    if export is None or not (Path(export) / "meta.json").exists():
        return None
    return json.loads((Path(export) / "meta.json").read_text())["snapshot_date"]


def export_site(data_root: Path, out: Path, snapshot: date | None = None, previous: Path | None = None,
                revision_reason: str | None = None) -> dict:
    """Write the site export for the snapshot in gold. Returns counts.

    ``previous`` is the export the change report is compared with, to mark revised weeks
    (default: :func:`previous_export`). It is read before ``out`` is replaced.
    """
    gold = Path(data_root) / "gold"
    con = _con(gold)
    snap = snapshot_of(con)
    if snapshot is not None and snapshot != snap:
        raise SiteExportError(f"gold holds snapshot {snap}, not {snapshot}: build that snapshot first")

    out = Path(out)
    if out.exists() and not (out / "meta.json").exists():
        raise SiteExportError(f"{out} exists and is not a site export; refusing to replace it")
    previous = previous if previous is not None else previous_export(out, snap)
    prior = changes.load_previous(previous)
    prior_dates = prior_page_dates(previous, snap)
    previous_snapshot = _snapshot_of_export(previous)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    quarters = quarters_shown(con)
    medicaid = medicaid_cells(con, quarters)
    priced = {r[0] for r in con.sql("""select distinct w.ndc_product11 from ndc_wide w
                                        join fact_nadac_price n using (ndc11)
                                        where w.ndc_product11 is not null""").fetchall()}
    with_pages = priced | set(medicaid)

    cols = [c[0] for c in con.sql("select * from ndc_wide limit 0").description]
    packages = [dict(zip(cols, r)) for r in con.sql("select * from ndc_wide order by ndc_product11, ndc11").fetchall()]

    series: dict[str, list] = {}
    for ndc11, eff, per_unit, unit in con.sql("""
            select n.ndc11, n.effective_date, n.nadac_per_unit, n.pricing_unit
            from fact_nadac_price n join ndc_wide w using (ndc11) order by n.ndc11, n.effective_date""").fetchall():
        series.setdefault(ndc11, []).append({"effective_date": eff, "nadac_per_unit": per_unit,
                                             "pricing_unit": unit})

    by_product: dict[str, list[dict]] = {}
    ndc_shards: dict[str, list] = {}
    for p in packages:
        if p["ndc_product11"] is None:
            # A package with no product row (e.g. only in NSDE or NADAC): searchable, no page.
            ndc_shards.setdefault(p["ndc11"][:3], []).append(
                [p["ndc11"], None, "No product listing", p["labeler_name"], p["directory_status"], False])
        else:
            by_product.setdefault(p["ndc_product11"], []).append(p)

    name_shards: dict[str, dict] = {}
    changed = 0
    for p11, pkgs in by_product.items():
        head = pkgs[0]
        title = title_for(head["proprietary_name"], head["nonproprietary_name"], head["dosage_form"])
        page = p11 in with_pages
        for p in pkgs:
            ndc_shards.setdefault(p["ndc11"][:3], []).append(
                [p["ndc11"], p11, title, head["labeler_name"], p["directory_status"], page])
        # A list, not a set, so the first spelling met (brand, then generic, then substance) wins on every run.
        names = [head["proprietary_name"], head["nonproprietary_name"],
                 *(re.sub(r"\s+[\d.]+.*$", "", s) for s in _split(head["substances"]))]
        for n in names:
            k = name_key(n) if n else None
            if k:
                name_shards.setdefault(k, {}).setdefault(
                    (n.lower(), p11), [n, p11, title, head["labeler_name"], page, len(pkgs)])
        if not page:
            continue
        product = {
            "format_version": FORMAT_VERSION,
            "snapshot_date": snap,
            "ndc_product11": p11,
            "ndc_product11_hyphenated": hyphenate_product(p11),
            "title": title,
            "proprietary_name": head["proprietary_name"],
            "nonproprietary_name": head["nonproprietary_name"],
            "dosage_form": head["dosage_form"],
            "routes": _split(head["route_names"]),
            "marketing_category": head["marketing_category"],
            "application_number": head["application_number"],
            "dea_schedule": head["dea_schedule"],
            "labeler_code": head["labeler_code"],
            "labeler_name": head["labeler_name"],
            "substances": _split(head["substances"]),
            "pharm_classes_epc": _split(head["pharm_classes_epc"]),
            "packages": [{
                "ndc11": p["ndc11"], "ndc11_hyphenated": p["ndc11_hyphenated"],
                "description": p["package_description"], "directory_status": p["directory_status"],
                "marketing_start_date": p["marketing_start_date"], "marketing_end_date": p["marketing_end_date"],
                "rxcuis": _split(p["rxcuis"]), "rxnorm_names": _split(p["rxnorm_names"]),
                "hcpcs_codes": _split(p["hcpcs_codes"]),
                "nadac": ({"nadac_per_unit": p["nadac_per_unit"], "pricing_unit": p["nadac_pricing_unit"],
                           "effective_date": p["nadac_effective_date"], "status": "reported"}
                          if p["nadac_per_unit"] is not None
                          else {"nadac_per_unit": None, "pricing_unit": None, "effective_date": None,
                                "status": "no_nadac"}),
                "nadac_series": series.get(p["ndc11"], []),
            } for p in pkgs],
            "states": states_block(medicaid.get(p11), quarters),
            "part_b": {"status": "not_published",
                       "reason": "The NADAC to Part B unit conversion has not been checked on real rows yet."},
            "license": LICENSE,
            "credit": CREDIT,
        }
        h = content_hash(product)
        before = prior_dates.get(p11)
        product["content_hash"] = h
        product["last_changed"] = before[1] if before and before[0] == h else snap
        changed += product["last_changed"] == snap
        _write(out / "products" / f"{p11}.json", product)

    for k, rows in ndc_shards.items():
        _write(out / "search" / "ndc" / f"{k}.json", sorted(rows, key=lambda r: r[0]))
    for k, entries in name_shards.items():
        _write(out / "search" / "names" / f"{k}.json", sorted(entries.values(), key=lambda e: (e[0].lower(), e[1])))

    weekly = changes.export_changes(gold, out, with_pages & set(by_product), _write, title_for,
                                    {"license": LICENSE, "credit": CREDIT},
                                    previous=prior, revision_reason=revision_reason)

    counts = {"packages": len(packages), "products": len(by_product), "product_pages": len(with_pages & set(by_product)),
              "product_pages_changed": changed,
              "ndc_shards": len(ndc_shards), "name_shards": len(name_shards), "change_weeks": len(weekly["weeks"])}
    _write(out / "schema.json", schema_document())
    _write(out / "meta.json", {
        "format_version": FORMAT_VERSION,
        "snapshot_date": snap,
        "medicaid_quarters": [quarter_label(y, q) for y, q in quarters],
        "counts": counts,
        "states": [{"state_code": k, "state": v} for k, v in sorted(STATE_NAMES.items(), key=lambda kv: kv[1])],
        "search": {"ndc_shard": "first 3 digits of the 11-digit NDC",
                   "ndc_row": ["ndc11", "ndc_product11", "title", "labeler_name", "directory_status", "has_page"],
                   "name_shard": "first 2 letters or digits of the name, lower case",
                   "name_row": ["name", "ndc_product11", "title", "labeler_name", "has_page", "package_count"]},
        "page_dates": {"previous_export_snapshot": previous_snapshot,
                       "last_changed": "snapshot in which the page's data last changed, compared with the "
                                       "previous export; content_hash is sha256 of that data"},
        "changes": {"index": "changes/index.json", "week": "changes/<snapshot_date>.json",
                    "latest": weekly["weeks"][0]["snapshot_date"] if weekly["weeks"] else None},
        "license": LICENSE,
        "credit": CREDIT,
        "sources": ["FDA NDC Directory", "FDA NSDE", "NLM RxNorm (Current Prescribable Content)",
                    "CMS NADAC", "CMS ASP pricing files", "CMS State Drug Utilization Data"],
    })
    log.info("site export %s: %s", snap, counts)
    return {"snapshot_date": snap.isoformat(), **counts}
