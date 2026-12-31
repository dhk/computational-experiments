"""The weekly change report for fcc-wireless.dhk.io: what changed between two consecutive snapshots.

Written by ``fccasr site-export`` into ``<export>/changes/`` (and so run by every weekly release), for
the site's ``/changes/`` pages, in the shape of drugs.dhk.io's change report (Experiment 002):

    changes/index.json              every week, newest first, with its counts and opening sentence
    changes/<date>.json             one week: prose, counts, notable shifts, summary tables, every
                                    structure change and the licences with the most changed records
    changes/<date>/structures.csv   every structure change that week (fact_registration_change)
    changes/<date>/licences.csv     every licence record change that week (uls_fact_change)

It reads gold only: ``fact_registration_change`` and ``uls_fact_change``, which ``build`` and
``uls-build`` already write, plus the dimensions for place, type, owner and service. It recomputes
nothing about what changed, so the report and the BigQuery and Hugging Face tables agree. Each week is
filtered by ``change_date`` from Parquet, so memory stays small however many weeks there are.

Rules, as for the rest of the export: no street address, contact detail or licensee name; an owner's
name only where gold publishes it; a missing value is null, never 0. The sentences are made here, once,
so the page, its Markdown twin, the JSON and the feed say the same thing.
"""

from __future__ import annotations

import csv
import json
import shutil
from datetime import date
from pathlib import Path

import duckdb

from .schema import STATUS_CODES, structure_type_label

FORMAT_VERSION = 1
# Lists the JSON carries in full only when they are this short; longer ones are cut, and the CSV has every row.
STRUCTURE_ROWS_IN_JSON = 2000
TOP_LICENCES = 25
# Notable shifts: a count against the average of up to this many earlier weeks.
NOTABLE_WINDOW = 4
NOTABLE_MIN_COUNT = 20
NOTABLE_RATIO = 2.0
NOTABLE_LIMIT = 10

# Licence status codes in the ULS HD record. The code is always shown beside the label.
LICENCE_STATUS = {"A": "Active", "C": "Cancelled", "E": "Expired", "L": "Pending legal status",
                  "P": "Parent station cancelled", "T": "Terminated", "X": "Term pending"}
STRUCTURE_CHANGE_TYPES = ("insert", "delete", "relocate", "status_change", "owner_change", "height_change")
STRUCTURE_WORDS = {"insert": "new", "delete": "removed", "relocate": "moved", "status_change": "status changed",
                   "owner_change": "owner changed", "height_change": "height changed"}
ULS_ENTITIES = ("licence", "location", "antenna", "frequency", "path")
ULS_ENTITY_PLURAL = {"licence": "licences", "location": "locations", "antenna": "antennas",
                     "frequency": "frequency records", "path": "microwave paths"}
ULS_CHANGE_TYPES = ("insert", "delete", "update")
ULS_WORDS = {"insert": "added", "delete": "removed", "update": "changed"}

STRUCTURE_CSV_COLUMNS = (
    "change_date", "previous_snapshot_date", "registration_number", "change_type", "structure_type",
    "structure_type_label", "city", "state_code", "status_before", "status_after", "status_before_label",
    "status_after_label", "owner_before", "owner_after",
    "latitude_before", "longitude_before", "latitude_after", "longitude_after", "height_agl_m_before",
    "height_agl_m_after", "height_amsl_m_before", "height_amsl_m_after", "has_page", "page_url", "asr_record_url")
LICENCE_CSV_COLUMNS = (
    "change_date", "previous_snapshot_date", "entity", "change_type", "unique_system_identifier", "call_sign",
    "service_group", "radio_service_code", "location_number", "antenna_number", "frequency_assigned",
    "freq_seq_id", "path_number", "changed_fields", "license_status_before", "license_status_after",
    "latitude_before", "longitude_before", "latitude_after", "longitude_after", "uls_record_url")

int_ = "{:,}".format


def _q(path: Path) -> str:
    return "read_parquet('" + str(path).replace("'", "''") + "')"


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{int_(n)} {one if n == 1 else (many or one + 's')}"


def _status_label(code: str | None, table: dict) -> str:
    if code is None:
        return "none"
    return f"{table.get(code, 'unknown')} ({code})"


def _snapshots(con, path: Path, table_col: str = "snapshot_date") -> list[date]:
    if not path.exists():
        return []
    return [r[0] for r in con.sql(f"select distinct {table_col} from {_q(path)} order by 1").fetchall()]


def _weeks(asr_snaps: list[date], uls_snaps: list[date], through: date, uls_through: date | None) -> list[dict]:
    """Every week after the first snapshot of either source, oldest first, with what it compares."""
    asr = [d for d in asr_snaps if d <= through]
    uls = [d for d in uls_snaps if uls_through is None or d <= uls_through]
    out = []
    for d in sorted(set(asr[1:]) | set(uls[1:])):
        prev_asr = max((x for x in asr if x < d), default=None) if d in asr else None
        prev_uls = max((x for x in uls if x < d), default=None) if d in uls else None
        out.append({"snapshot_date": d, "structures_previous": prev_asr, "licences_previous": prev_uls})
    return out


class _Reader:
    """The gold files the report reads, as DuckDB views; any that are missing are skipped."""

    def __init__(self, gold: Path, uls_gold: Path | None):
        self.con = duckdb.connect()
        self.asr_change = gold / "fact_registration_change.parquet"
        self.asr_snap = gold / "fact_registration_snapshot.parquet"
        self.uls_change = uls_gold / "uls_fact_change.parquet" if uls_gold else None
        self.uls_snap = uls_gold / "uls_fact_antenna_snapshot.parquet" if uls_gold else None
        self.has_asr = self.asr_change.exists()
        self.has_uls = bool(self.uls_change and self.uls_change.exists())
        if self.has_asr:
            self.con.sql(f"create view asr_change as select * from {_q(self.asr_change)}")
            self.con.sql(f"create view dim_structure as select * from {_q(gold / 'dim_structure.parquet')}")
            self.con.sql(f"create view dim_owner as select * from {_q(gold / 'dim_owner.parquet')}")
        if self.has_uls:
            self.con.sql(f"create view uls_change as select * from {_q(self.uls_change)}")
            self.con.sql(f"create view uls_dim_licence as select * from {_q(uls_gold / 'uls_dim_licence.parquet')}")

    def rows(self, sql: str, params: list | None = None) -> list[dict]:
        cur = self.con.execute(sql, params or [])
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


STRUCTURE_ROWS_SQL = """
select c.change_date, c.previous_snapshot_date, c.registration_number, c.change_type,
       s.structure_type, s.structure_city as city, s.structure_state_code as state_code,
       c.status_before, c.status_after,
       ob.entity_name as owner_before_name, coalesce(ob.name_withheld, false) as owner_before_withheld,
       oa.entity_name as owner_after_name, coalesce(oa.name_withheld, false) as owner_after_withheld,
       c.lat_before, c.lon_before, c.lat_after, c.lon_after,
       c.height_agl_before, c.height_agl_after, c.height_amsl_before, c.height_amsl_after,
       s.asr_record_url
from asr_change c
left join dim_structure s on s.registration_number = c.registration_number
left join dim_owner ob on ob.owner_sk = c.owner_sk_before
left join dim_owner oa on oa.owner_sk = c.owner_sk_after
where c.change_date = ?
order by c.registration_number, c.change_type
"""

# One service per licence: the licence version in force at the change date, or, for a licence deleted that
# week, the last version before it. A version that starts later never colours an earlier week.
LICENCE_ROWS_SQL = """
with wk as (select * from uls_change where change_date = $d),
svc as (
    -- the whole latest row, so a version that leaves the service blank stays blank
    select unique_system_identifier, service_group, radio_service_code
    from uls_dim_licence
    where unique_system_identifier in (select unique_system_identifier from wk) and valid_from <= $d
    qualify row_number() over (partition by unique_system_identifier order by valid_from desc) = 1
)
select wk.change_date, wk.previous_snapshot_date, wk.entity, wk.change_type, wk.unique_system_identifier,
       wk.call_sign, svc.service_group, svc.radio_service_code, wk.location_number, wk.antenna_number,
       wk.frequency_assigned, wk.freq_seq_id, wk.path_number, wk.changed_fields,
       wk.license_status_before, wk.license_status_after,
       wk.latitude_before, wk.longitude_before, wk.latitude_after, wk.longitude_after,
       'https://wireless2.fcc.gov/UlsApp/UlsSearch/license.jsp?licKey=' || wk.unique_system_identifier::varchar
           as uls_record_url
from wk left join svc using (unique_system_identifier)
order by wk.entity, wk.unique_system_identifier, wk.location_number, wk.antenna_number, wk.frequency_assigned,
         wk.freq_seq_id, wk.path_number, wk.change_type
"""


def _owner(name, withheld) -> str | None:
    if name:
        return name
    return "Name withheld" if withheld else None


def _r(v, nd=1):
    return None if v is None else round(float(v), nd)


def _structure_rows(rd: _Reader, d: date, has_page: set[str], site_url: str) -> list[dict]:
    from .site_export import place_name  # site_export calls this module
    out = []
    for r in rd.rows(STRUCTURE_ROWS_SQL, [d]):
        reg = r["registration_number"]
        out.append({
            "change_date": r["change_date"].isoformat(), "previous_snapshot_date": r["previous_snapshot_date"].isoformat(),
            "registration_number": reg, "change_type": r["change_type"], "structure_type": r["structure_type"],
            "structure_type_label": structure_type_label(r["structure_type"]),
            "city": place_name(r["city"]), "state_code": (r["state_code"] or "").strip().upper() or None,
            "status_before": r["status_before"], "status_after": r["status_after"],
            "status_before_label": _status_label(r["status_before"], STATUS_CODES) if r["status_before"] else None,
            "status_after_label": _status_label(r["status_after"], STATUS_CODES) if r["status_after"] else None,
            "owner_before": _owner(r["owner_before_name"], r["owner_before_withheld"]),
            "owner_after": _owner(r["owner_after_name"], r["owner_after_withheld"]),
            "latitude_before": _r(r["lat_before"], 5), "longitude_before": _r(r["lon_before"], 5),
            "latitude_after": _r(r["lat_after"], 5), "longitude_after": _r(r["lon_after"], 5),
            "height_agl_m_before": _r(r["height_agl_before"]), "height_agl_m_after": _r(r["height_agl_after"]),
            "height_amsl_m_before": _r(r["height_amsl_before"]), "height_amsl_m_after": _r(r["height_amsl_after"]),
            "has_page": reg in has_page,
            "page_url": f"{site_url}/structures/{reg}/" if reg in has_page else None,
            "asr_record_url": r["asr_record_url"],
        })
    return out


def _write_csv(path: Path, columns, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(columns)
        for r in rows:
            w.writerow(["" if r.get(c) is None else (str(r[c]).lower() if isinstance(r[c], bool) else r[c])
                        for c in columns])


def _licence_csv(rd: _Reader, d: date, path: Path) -> int:
    """Stream the week's licence rows to CSV with DuckDB, so a large week never sits in Python."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rd.con.execute(f"create or replace temp table wk_rows as {LICENCE_ROWS_SQL}", {"d": d})
    rel = rd.con.execute("select * from wk_rows")
    n = 0
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(LICENCE_CSV_COLUMNS)
        while batch := rel.fetchmany(10_000):
            for r in batch:
                w.writerow(["" if v is None else (v.isoformat() if isinstance(v, date) else v) for v in r])
            n += len(batch)
    return n


def _licence_aggregates(rd: _Reader, d: date) -> dict:
    """Counts for the week; reads wk_rows, which _licence_csv has just made for the same week."""
    con, p = rd.con, [d]
    by_entity = {e: {t: 0 for t in ULS_CHANGE_TYPES} for e in ULS_ENTITIES}
    for e, t, n in con.execute("select entity, change_type, count(*) from uls_change where change_date = ? "
                               "group by 1, 2", p).fetchall():
        by_entity.setdefault(e, {t2: 0 for t2 in ULS_CHANGE_TYPES})[t] = n
    fields = con.execute("""select entity, field, count(*) from (
            select entity, unnest(string_split(changed_fields, ',')) as field from uls_change
            where change_date = ? and change_type = 'update')
        group by 1, 2 order by 3 desc, 1, 2""", p).fetchall()
    moves = con.execute("""select license_status_before, license_status_after, count(*) from uls_change
        where change_date = ? and entity = 'licence' and license_status_before is distinct from license_status_after
        group by 1, 2 order by 3 desc, 1 nulls first, 2 nulls first""", p).fetchall()
    service = con.execute("""
        select coalesce(service_group, 'Not given') as service_group, coalesce(radio_service_code, '??') as code,
               count(*) filter (where entity = 'licence' and change_type = 'insert') as new_licences,
               count(*) filter (where entity = 'licence' and change_type = 'delete') as removed_licences,
               count(*) filter (where entity = 'licence' and license_status_before = 'A'
                                and license_status_after is distinct from 'A') as left_active,
               count(*) filter (where entity = 'licence' and license_status_after = 'A'
                                and license_status_before is distinct from 'A') as became_active,
               count(*) as records_changed,
               count(distinct unique_system_identifier) as licences_touched
        from wk_rows group by 1, 2 order by records_changed desc, 1, 2""").fetchall()
    # One entry per licence: a call sign that changed that week can differ between its rows.
    top = con.execute(f"""
        select min(call_sign), unique_system_identifier, any_value(service_group), any_value(radio_service_code),
               count(*) as records,
               string_agg(distinct entity || ' ' || change_type, ', ' order by entity || ' ' || change_type),
               any_value(uls_record_url)
        from wk_rows group by unique_system_identifier order by records desc, 1, unique_system_identifier
        limit {TOP_LICENCES}"""
                      ).fetchall()
    return {
        "by_entity": by_entity,
        "updated_fields": [{"record": e, "field": f, "records": n} for e, f, n in fields],
        "licence_status_moves": [{"from": a, "from_label": _status_label(a, LICENCE_STATUS), "to": b,
                                  "to_label": _status_label(b, LICENCE_STATUS), "licences": n} for a, b, n in moves],
        "by_service": [{"service_group": g, "radio_service_code": c, "new_licences": a, "removed_licences": b,
                        "left_active": la, "became_active": ba, "records_changed": rc, "licences_touched": lt}
                       for g, c, a, b, la, ba, rc, lt in service],
        "top_licences": [{"call_sign": cs, "unique_system_identifier": usi, "service_group": g, "radio_service_code": c,
                          "records": n, "changes": what, "uls_record_url": url}
                         for cs, usi, g, c, n, what, url in top],
    }


def _structure_aggregates(rows: list[dict]) -> dict:
    counts = {t: 0 for t in STRUCTURE_CHANGE_TYPES}
    by_state: dict[str, dict] = {}
    by_type: dict[str, dict] = {}
    moves: dict[tuple, int] = {}
    for r in rows:
        t = r["change_type"]
        counts[t] = counts.get(t, 0) + 1
        st = r["state_code"] or "Not given"
        by_state.setdefault(st, {k: 0 for k in STRUCTURE_CHANGE_TYPES})[t] += 1
        by_type.setdefault(r["structure_type_label"], {k: 0 for k in STRUCTURE_CHANGE_TYPES})[t] += 1
        if t == "status_change":
            k = (r["status_before"], r["status_after"])
            moves[k] = moves.get(k, 0) + 1

    def table(d: dict, key: str) -> list[dict]:
        out = [{key: k, **v, "total": sum(v.values())} for k, v in d.items()]
        return sorted(out, key=lambda x: (-x["total"], x[key]))

    return {
        "counts": counts,
        "by_state": table(by_state, "state_code"),
        "by_type": table(by_type, "structure_type_label"),
        "status_moves": [{"from": a, "from_label": _status_label(a, STATUS_CODES), "to": b,
                          "to_label": _status_label(b, STATUS_CODES), "structures": n}
                         for (a, b), n in sorted(moves.items(), key=lambda kv: (-kv[1], str(kv[0])))],
    }


def _measures(week: dict) -> dict[str, tuple[str, int]]:
    """Every count the notable-shift check compares, as key -> (words, count)."""
    out: dict[str, tuple[str, int]] = {}
    s = week.get("structures")
    if s:
        for t, n in s["counts"].items():
            out[f"structures.{t}"] = (f"Structures {STRUCTURE_WORDS[t]}", n)
    lic = week.get("licences")
    if lic:
        for e, by in lic["by_entity"].items():
            for t, n in by.items():
                out[f"licences.{e}.{t}"] = (f"{ULS_ENTITY_PLURAL.get(e, e).capitalize()} {ULS_WORDS[t]}", n)
        for m in lic["licence_status_moves"]:
            out[f"licences.status.{m['from']}>{m['to']}"] = (
                f"Licences moving from {m['from_label']} to {m['to_label']}", m["licences"])
    return out


def _notable(this: dict, earlier: list[dict]) -> list[dict]:
    """Counts well above or below the average of the earlier weeks that compared the same source."""
    now = _measures(this)
    past = [_measures(w) for w in earlier[-NOTABLE_WINDOW:]]
    out = []
    keys = set(now) | {k for p in past for k in p}
    for k in keys:
        words = (now.get(k) or next(p[k] for p in past if k in p))[0]
        n = now.get(k, (words, 0))[1]
        source = k.split(".")[0]
        comparable = [p.get(k, (words, 0))[1] for p, w in zip(past, earlier[-NOTABLE_WINDOW:]) if w.get(source)]
        if not comparable or not this.get(source):
            continue
        avg = sum(comparable) / len(comparable)
        if max(n, avg) < NOTABLE_MIN_COUNT:
            continue
        ratio = (n / avg) if avg else None
        if ratio is not None and 1 / NOTABLE_RATIO < ratio < NOTABLE_RATIO:
            continue
        if ratio is None:
            text = f"{words}: {int_(n)}, against none in the previous {_plural(len(comparable), 'week')}."
        elif ratio >= NOTABLE_RATIO:
            text = (f"{words}: {int_(n)}, {ratio:.1f} times the average of the previous "
                    f"{_plural(len(comparable), 'week')} ({avg:,.0f}).")
        else:
            text = (f"{words}: {int_(n)}, down from an average of {avg:,.0f} over the previous "
                    f"{_plural(len(comparable), 'week')}.")
        out.append({"measure": k, "label": words, "this_week": n, "recent_average": round(avg, 1),
                    "weeks_compared": len(comparable), "ratio": round(ratio, 2) if ratio is not None else None,
                    "text": text})
    def strength(x: dict) -> float:
        r = x["ratio"]
        return float("inf") if r is None else (r if r >= 1 else (1 / r if r else float("inf")))

    out.sort(key=lambda x: (-strength(x), -x["this_week"], x["measure"]))
    return out[:NOTABLE_LIMIT]


ULS_ENTITY_ONE = {"licence": "licence", "location": "location", "antenna": "antenna",
                  "frequency": "frequency record", "path": "microwave path"}


def _summary(week: dict) -> list[str]:
    """The week in sentences, answer first. Each sentence stands alone, for agents that quote one."""
    d = week["snapshot_date"]
    out = []
    s, lic = week.get("structures"), week.get("licences")
    if s:
        c = s["counts"]
        total = sum(c.values())
        if total:
            parts = [f"{int_(c[t])} {STRUCTURE_WORDS[t]}" for t in STRUCTURE_CHANGE_TYPES if c.get(t)]
            out.append(f"Between the FCC Antenna Structure Registration snapshots of {s['previous_snapshot_date']} "
                       f"and {d}, {_plural(total, 'structure change')} were recorded: {', '.join(parts)}."
                       .replace("1 structure change were", "1 structure change was"))
            top = [x for x in s["by_state"] if x["state_code"] != "Not given"][:3]
            if top:
                out.append("The most structure changes that week were in " + ", ".join(
                    f"{x['state_code']} ({int_(x['total'])})" for x in top) + ".")
        else:
            out.append(f"No structure changed in the FCC Antenna Structure Registration between "
                       f"{s['previous_snapshot_date']} and {d}.")
    else:
        out.append(f"The FCC Antenna Structure Registration was not compared for the week to {d}: "
                   "no snapshot was built for both weeks.")
    if lic:
        be = lic["by_entity"]
        lc = be.get("licence", {})
        recs = sum(sum(v.values()) for v in be.values())
        others = [_plural(sum(be.get(e, {}).values()), ULS_ENTITY_ONE[e], ULS_ENTITY_PLURAL[e])
                  for e in ULS_ENTITIES[1:]]
        out.append(f"Between the FCC Universal Licensing System snapshots of {lic['previous_snapshot_date']} and {d}, "
                   f"{_plural(recs, 'licence record')} changed: {_plural(lc.get('insert', 0), 'licence')} added, "
                   f"{int_(lc.get('delete', 0))} removed and {int_(lc.get('update', 0))} changed, and "
                   f"{', '.join(others[:-1])} and {others[-1]} added, removed or changed.")
        moves = lic["licence_status_moves"][:3]
        if moves:
            out.append("The largest licence status moves were " + "; ".join(
                f"{m['from_label']} to {m['to_label']}: {_plural(m['licences'], 'licence')}" for m in moves) + ".")
        svc = [x for x in lic["by_service"] if x["records_changed"]][:2]
        if svc:
            out.append("Most changed records were in " + " and ".join(
                f"{x['service_group']} (radio service {x['radio_service_code']}: "
                f"{_plural(x['records_changed'], 'record')} on {_plural(x['licences_touched'], 'licence')})"
                for x in svc) + ".")
    else:
        out.append(f"The FCC Universal Licensing System was not compared for the week to {d}: "
                   "no snapshot was built for both weeks.")
    for n in week.get("notable", [])[:3]:
        out.append("Notable: " + n["text"])
    return out


BQ_GOLD = "computational-experiments.fcc_wireless"
HF_DATASET = "https://huggingface.co/datasets/davehk/fcc-wireless-towers-and-links"
FCC_ARCHIVE_NOTE = ("The FCC publishes only the current week's complete files and keeps no archive, so an older file "
                    "cannot be downloaded again; its SHA-256 lets anyone check a copy they hold.")


def _fcc_files(raw_root: Path, source: str, snap: date) -> list[dict]:
    """The FCC files a snapshot was built from, as its download manifest records them."""
    f = raw_root / snap.isoformat() / "manifest.json"
    if not f.exists():
        return []
    files = json.loads(f.read_text()).get("files", {})
    return [{"source": source, "snapshot_date": snap.isoformat(), "family": fam, "file": e.get("file"),
             "url": e.get("url"), "last_modified": e.get("last_modified"), "retrieved_at": e.get("retrieved_at"),
             "bytes": e.get("bytes"), "sha256": e.get("sha256")} for fam, e in sorted(files.items())]


def _sources(data_root: Path, d: date, w: dict) -> dict:
    """Where every figure in a week comes from, and how to check it: the FCC files on both sides of the
    comparison, a BigQuery query that returns the same counts, and the Hugging Face release."""
    files, queries = [], []
    if w["structures_previous"]:
        for snap in (w["structures_previous"], d):
            files += _fcc_files(data_root / "raw", "Antenna Structure Registration", snap)
        queries.append({"name": "Structure changes by kind", "table": f"{BQ_GOLD}.fact_registration_change",
                        "sql": f"select change_type, count(*) as structures\nfrom `{BQ_GOLD}.fact_registration_change`\n"
                               f"where change_date = '{d.isoformat()}'\ngroup by 1 order by 1"})
    if w["licences_previous"]:
        for snap in (w["licences_previous"], d):
            files += _fcc_files(data_root / "uls" / "raw", "Universal Licensing System", snap)
        queries.append({"name": "Licence record changes by kind", "table": f"{BQ_GOLD}.uls_fact_change",
                        "sql": f"select entity, change_type, count(*) as records\nfrom `{BQ_GOLD}.uls_fact_change`\n"
                               f"where change_date = '{d.isoformat()}'\ngroup by 1, 2 order by 1, 2"})
    tag = f"snapshot-{d.isoformat()}"
    released = (data_root / "release" / d.isoformat() / "published.json").exists()
    return {
        "fcc_files": files,
        "fcc_note": FCC_ARCHIVE_NOTE,
        "fcc_pages": ["https://www.fcc.gov/wireless/systems-utilities/antenna-structure-registration",
                      "https://www.fcc.gov/wireless/systems-utilities/universal-licensing-system"],
        "bigquery": queries,
        "hugging_face": {"dataset_url": HF_DATASET, "tag": tag if released else None,
                         "tag_url": f"{HF_DATASET}/tree/{tag}" if released else None,
                         "files": ["data/asr/fact_registration_change.parquet", "data/uls/uls_fact_change.parquet"]},
    }


def _headline(week: dict) -> dict:
    """The counts the index and the feed show for a week."""
    s, lic = week.get("structures"), week.get("licences")
    h = {"structure_changes": sum(s["counts"].values()) if s else None,
         "new_structures": s["counts"]["insert"] if s else None,
         "removed_structures": s["counts"]["delete"] if s else None,
         "licence_records_changed": sum(sum(v.values()) for v in lic["by_entity"].values()) if lic else None,
         "new_licences": lic["by_entity"]["licence"]["insert"] if lic else None,
         "removed_licences": lic["by_entity"]["licence"]["delete"] if lic else None,
         "licences_leaving_active": sum(m["licences"] for m in lic["licence_status_moves"] if m["from"] == "A")
         if lic else None}
    return h


def export(gold: Path, uls_gold: Path | None, out: Path, through: date, uls_through: date | None,
           has_page: set[str], license: str, credit: str, site_url: str = "https://fcc-wireless.dhk.io") -> dict:
    """Write ``out/changes/`` for every week up to ``through`` (ASR) and ``uls_through`` (ULS); return the index."""
    gold, out = Path(gold), Path(out)
    rd = _Reader(gold, Path(uls_gold) if uls_gold else None)
    dest = out / "changes"
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    asr_snaps = _snapshots(rd.con, rd.asr_snap) if rd.has_asr else []
    uls_snaps = _snapshots(rd.con, rd.uls_snap) if rd.has_uls else []
    weeks: list[dict] = []
    for w in _weeks(asr_snaps, uls_snaps, through, uls_through):
        d = w["snapshot_date"]
        base = f"/changes/{d.isoformat()}"
        week: dict = {"format_version": FORMAT_VERSION, "snapshot_date": d.isoformat(),
                      "title": f"What changed in the week to {d.strftime('%B')} {d.day}, {d.year}"}
        downloads = []
        if w["structures_previous"]:
            rows = _structure_rows(rd, d, has_page, site_url)
            agg = _structure_aggregates(rows)
            week["structures"] = {"previous_snapshot_date": w["structures_previous"].isoformat(), **agg,
                                  "rows_total": len(rows), "rows": rows[:STRUCTURE_ROWS_IN_JSON]}
            _write_csv(dest / d.isoformat() / "structures.csv", STRUCTURE_CSV_COLUMNS, rows)
            downloads.append({"name": "Every structure change", "url": f"{base}/structures.csv",
                              "format": "text/csv", "rows": len(rows), "source_table": "fcc_wireless.fact_registration_change"})
        if w["licences_previous"]:
            n = _licence_csv(rd, d, dest / d.isoformat() / "licences.csv")
            week["licences"] = {"previous_snapshot_date": w["licences_previous"].isoformat(),
                                **_licence_aggregates(rd, d), "rows_total": n}
            downloads.append({"name": "Every licence record change", "url": f"{base}/licences.csv",
                              "format": "text/csv", "rows": n, "source_table": "fcc_wireless.uls_fact_change"})
        week["previous_snapshot_date"] = min(
            (x for x in (w["structures_previous"], w["licences_previous"]) if x)).isoformat()
        week["notable"] = _notable(week, weeks)
        week["summary"] = _summary(week)
        week["headline"] = _headline(week)
        week["downloads"] = [{"name": "This week as JSON", "url": f"{base}.json", "format": "application/json"},
                             {"name": "This week as Markdown", "url": f"{base}.md", "format": "text/markdown"},
                             *downloads]
        week["sources"] = _sources(gold.parent, d, w)
        week["license"], week["credit"] = license, credit
        weeks.append(week)
        (dest / f"{d.isoformat()}.json").write_text(json.dumps(week, indent=1, ensure_ascii=False) + "\n")
    index = {
        "format_version": FORMAT_VERSION,
        "through": through.isoformat(),
        "weeks": [{"snapshot_date": w["snapshot_date"], "previous_snapshot_date": w["previous_snapshot_date"],
                   "title": w["title"], "headline": w["headline"], "opening": w["summary"][0],
                   "notable": len(w["notable"])} for w in reversed(weeks)],
        "license": license, "credit": credit,
    }
    (dest / "index.json").write_text(json.dumps(index, indent=1, ensure_ascii=False) + "\n")
    return index
