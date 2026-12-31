"""Site export: static JSON for the public tower site, fcc-wireless.dhk.io.

The same shape as Experiment 002's ``ndcx site-export`` for drugs.dhk.io: this module reads
gold Parquet only (ASR gold, and ULS gold when it is there; never bronze or silver) and writes
a folder of JSON that the site in ``site/`` renders into pages, Markdown twins and data.json
files. Everything a page shows comes from these files, so page, Markdown and JSON agree by
construction, and the site's tests check that they do.

Rules:

- Pages: one per structure that passes the gate (``GATES``). Every structure with coordinates,
  whatever its status, is still in the search index and on the map.
- Owner: the name only where gold publishes it. Where gold withholds it (DHK's rules, PR 44 and
  #64) the page says "Name withheld" and links to the FCC's own record.
- No street address, licensee name or contact detail is exported: a structure is placed by city,
  state, ZIP code and coordinates, and a licence by call sign, service and the FCC's record.
- Structure files carry no snapshot date, so a page changes only when its own data does.
- A missing value is null, never 0.
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import duckdb

from .gold import ASR_RECORD_URL
from .schema import structure_group, structure_type_label
from .uls.gold import ULS_RECORD_URL

FORMAT_VERSION = 1
LICENSE = "CC BY 4.0"
CREDIT = ("Dave Holmes-Kinsella (github.com/dhk/computational-experiments), from the FCC Antenna Structure "
          "Registration and Universal Licensing System public data. Not affiliated with or endorsed by the FCC.")
SOURCES = ["https://www.fcc.gov/wireless/systems-utilities/antenna-structure-registration",
           "https://www.fcc.gov/wireless/systems-utilities/universal-licensing-system"]
CURRENT_STATUSES = ("Constructed", "Granted")  # the map's default view
# Which structures get a page. "current" (the default) pages every built or granted structure, so a
# tower has a page before its licences arrive and the snapshot deltas can show them coming in;
# "linked" keeps pages to structures with licensed transmitters or microwave paths.
GATES = ("linked", "current")
DEFAULT_GATE = "current"
MAP_ZOOM = 12
# Structures the FCC files with no state still need a hub that links them, or crawlers never reach them.
NO_STATE = "XX"
NO_STATE_NAME = "State not given"

STATE_NAMES = {
    "AK": "Alaska", "AL": "Alabama", "AR": "Arkansas", "AS": "American Samoa", "AZ": "Arizona",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DC": "District of Columbia", "DE": "Delaware",
    "FL": "Florida", "GA": "Georgia", "GU": "Guam", "HI": "Hawaii", "IA": "Iowa", "ID": "Idaho",
    "IL": "Illinois", "IN": "Indiana", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "MA": "Massachusetts", "MD": "Maryland", "ME": "Maine", "MI": "Michigan", "MN": "Minnesota",
    "MO": "Missouri", "MP": "Northern Mariana Islands", "MS": "Mississippi", "MT": "Montana",
    "NC": "North Carolina", "ND": "North Dakota", "NE": "Nebraska", "NH": "New Hampshire", "NJ": "New Jersey",
    "NM": "New Mexico", "NV": "Nevada", "NY": "New York", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "PR": "Puerto Rico", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VA": "Virginia",
    "VI": "U.S. Virgin Islands", "VT": "Vermont", "WA": "Washington", "WI": "Wisconsin",
    "WV": "West Virginia", "WY": "Wyoming",
}

_ASR_NEEDED = ("fact_registration_snapshot", "dim_structure", "dim_owner", "dim_status")
_ULS_NEEDED = ("uls_fact_antenna_snapshot", "uls_fact_microwave_path")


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


def _num(v, nd: int = 1):
    return None if v is None else round(float(v), nd)


def clean_text(v: str | None) -> str | None:
    """Collapse runs of whitespace, as HTML and Markdown do, so the JSON twin says the same thing."""
    if v is None:
        return None
    s = " ".join(str(v).split())
    return s or None


def slugify(text: str | None) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s or "unknown"


def place_name(city: str | None) -> str | None:
    """FCC files cities in capitals; show them in title case ("SAINT LOUIS" -> "Saint Louis")."""
    if not city or not city.strip():
        return None
    return " ".join(w.capitalize() if w.isalpha() else w.title() for w in city.strip().split())


def title_for(type_label: str, city: str | None, state_code: str | None, reg: str) -> str:
    where = ", ".join(x for x in (city, state_code) if x)
    return f"{type_label} {'in ' + where + ' ' if where else ''}(ASR {reg})"


def map_url(lat: float, lon: float, reg: str) -> str:
    return f"/#map={MAP_ZOOM}/{lat:.4f}/{lon:.4f}&s={reg}"


def _con(gold: Path, uls_gold: Path | None) -> tuple[duckdb.DuckDBPyConnection, bool]:
    con = duckdb.connect()
    for t in _ASR_NEEDED:
        p = gold / f"{t}.parquet"
        if not p.exists():
            raise SiteExportError(f"gold table missing: {p} (run `fccasr build` first)")
        con.sql(f"create view {t} as select * from read_parquet('{p}')")
    has_uls = bool(uls_gold) and all((uls_gold / f"{t}.parquet").exists() for t in _ULS_NEEDED)
    if has_uls:
        for t in _ULS_NEEDED:
            con.sql(f"create view {t} as select * from read_parquet('{uls_gold / f'{t}.parquet'}')")
    return con, has_uls


STRUCTURES_SQL = """
select f.registration_number as reg, f.unique_system_identifier as usi, f.latitude as lat, f.longitude as lon,
       f.overall_height_above_ground as height_agl_m, f.height_of_structure as height_structure_m,
       f.ground_elevation as ground_elevation_m, f.overall_height_amsl as height_amsl_m,
       d.structure_type, d.structure_city, d.structure_state_code as state_code, d.county_code, d.zip_code,
       d.faa_study_number, d.date_faa_determination_issued, d.painting_and_lighting, d.mark_light_code,
       d.date_entered, d.coordinate_type_description,
       o.entity_name, coalesce(o.name_withheld, false) as name_withheld, o.entity_type,
       s.status, s.status_code, s.date_constructed, s.date_dismantled
from fact_registration_snapshot f
left join dim_structure d on d.structure_sk = f.structure_sk
left join dim_owner o on o.owner_sk = f.owner_sk
left join dim_status s on s.status_sk = f.status_sk
where f.snapshot_date = ? and f.latitude is not null and f.longitude is not null
order by f.registration_number
"""

STATUS_HISTORY_SQL = """
select registration_number as reg, status, status_code, valid_from, valid_to
from dim_status where status_code is not null
order by registration_number, valid_from
"""

ANTENNAS_SQL = """
select asr_registration_number as reg, call_sign, service_group, radio_service_code, unique_system_identifier as usi,
       cast(frequency_min_mhz as double) as f, cast(azimuth_deg as double) as az,
       location_number, antenna_number
from uls_fact_antenna_snapshot
where snapshot_date = ? and license_status = 'A' and structure_sk is not null and asr_registration_number is not null
order by asr_registration_number, call_sign, location_number, antenna_number
"""

PATHS_SQL = """
select call_sign, service_group, radio_service_code, unique_system_identifier as usi, path_number,
       cast(frequency_min_mhz as double) as f, length_km,
       transmit_registration_number as tx_reg, receiver_registration_number as rx_reg,
       transmit_latitude as tx_lat, transmit_longitude as tx_lon,
       receiver_latitude as rx_lat, receiver_longitude as rx_lon
from uls_fact_microwave_path
where snapshot_date = ? and license_status = 'A'
  and (transmit_registration_number is not null or receiver_registration_number is not null)
order by call_sign, path_number
"""


def _service(r: dict) -> str:
    return f"{r.get('service_group') or 'Unknown service'} ({r.get('radio_service_code') or '??'})"


def _owner(r: dict) -> dict:
    name = clean_text(r["entity_name"])
    if name:
        return {"name": name, "status": "named", "entity_type": clean_text(r["entity_type"])}
    if r["name_withheld"]:
        return {"name": None, "status": "withheld", "entity_type": clean_text(r["entity_type"])}
    return {"name": None, "status": "not_given", "entity_type": clean_text(r["entity_type"])}


def export(gold: Path, out: Path, uls_gold: Path | None = None, snapshot_date: date | None = None,
           gate: str = DEFAULT_GATE, clean: bool = True, uls_snapshot_date: date | None = None) -> dict:
    """Write the site export for one ASR snapshot into ``out``; return its meta.

    Licences come from ``uls_snapshot_date``, by default the latest ULS snapshot on or before the ASR
    snapshot, so an export of an older week never mixes in licences from a later one."""
    if gate not in GATES:
        raise SiteExportError(f"unknown gate {gate!r}; one of {', '.join(GATES)}")
    gold, out = Path(gold), Path(out)
    con, has_uls = _con(gold, Path(uls_gold) if uls_gold else None)
    snap = snapshot_date or con.sql("select max(snapshot_date) from fact_registration_snapshot").fetchone()[0]
    if snap is None:
        raise SiteExportError("gold has no snapshot")
    uls_snap = None
    if has_uls:
        uls_snap = uls_snapshot_date or con.execute(
            "select max(snapshot_date) from uls_fact_antenna_snapshot where snapshot_date <= ?", [snap]).fetchone()[0]
        has_uls = uls_snap is not None

    def rows(sql: str, *params) -> list[dict]:
        cur = con.execute(sql, list(params))
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

    structures = rows(STRUCTURES_SQL, snap)
    if not structures:
        raise SiteExportError(f"no structures with coordinates on {snap}")
    by_reg = {r["reg"]: r for r in structures}
    history: dict[str, list] = {}
    for h in rows(STATUS_HISTORY_SQL):
        # Only what was known at the exported snapshot: a later version is left out, and the version
        # that spans the snapshot is the current one.
        if h["reg"] in by_reg and (h["valid_from"] is None or h["valid_from"] <= snap):
            to = h["valid_to"] if h["valid_to"] is not None and h["valid_to"] <= snap else None
            history.setdefault(h["reg"], []).append(
                {"status": h["status"], "status_code": h["status_code"], "valid_from": h["valid_from"],
                 "valid_to": to})

    antennas: dict[str, list] = {}
    paths: dict[str, list] = {}
    if has_uls:
        for a in rows(ANTENNAS_SQL, uls_snap):
            if a["reg"] in by_reg:
                antennas.setdefault(a["reg"], []).append(
                    {"call_sign": a["call_sign"], "service": _service(a), "frequency_mhz": _num(a["f"], 3),
                     "azimuth_deg": _num(a["az"]), "location_number": a["location_number"],
                     "antenna_number": a["antenna_number"],
                     "uls_record_url": f"{ULS_RECORD_URL}{a['usi']}" if a["usi"] is not None else None})
        for p in rows(PATHS_SQL, uls_snap):
            for end, here, there, lat, lon in (("transmit", p["tx_reg"], p["rx_reg"], p["rx_lat"], p["rx_lon"]),
                                               ("receive", p["rx_reg"], p["tx_reg"], p["tx_lat"], p["tx_lon"])):
                if here not in by_reg:
                    continue
                paths.setdefault(here, []).append(
                    {"call_sign": p["call_sign"], "service": _service(p), "path_number": p["path_number"],
                     "frequency_mhz": _num(p["f"], 3), "length_km": _num(p["length_km"], 2), "end": end,
                     "other_end": {"registration_number": there,
                                   "lat": _num(lat, 5), "lon": _num(lon, 5)},
                     "uls_record_url": f"{ULS_RECORD_URL}{p['usi']}" if p["usi"] is not None else None})

    def current(r: dict) -> bool:
        return r["status"] in CURRENT_STATUSES

    def paged(r: dict) -> bool:
        return current(r) and (gate == "current" or bool(antennas.get(r["reg"]) or paths.get(r["reg"])))

    has_page = {reg for reg, r in by_reg.items() if paged(r)}
    gate_counts = {"current": sum(current(r) for r in structures),
                   "linked": sum(current(r) and bool(antennas.get(r["reg"]) or paths.get(r["reg"])) for r in structures)}

    if clean and out.exists():
        for sub in ("structures", "places", "search", "changes"):
            shutil.rmtree(out / sub, ignore_errors=True)
        (out / "meta.json").unlink(missing_ok=True)
    for sub in ("structures", "places", "search/reg"):  # present even when no structure passes the gate
        (out / sub).mkdir(parents=True, exist_ok=True)

    places: dict[str, dict] = {}
    search: dict[str, list] = {}
    for reg in sorted(by_reg):
        r = by_reg[reg]
        label = structure_type_label(r["structure_type"])
        city = place_name(r["structure_city"])
        st = (r["state_code"] or "").strip().upper() or None
        title = title_for(label, city, st, reg)
        search.setdefault(reg[:3], []).append(
            [reg, title, st, city, r["status"], reg in has_page])
        if reg not in has_page:
            continue
        for p in paths.get(reg, []):
            o = p["other_end"]["registration_number"]
            p["other_end"]["has_page"] = bool(o and o in has_page)
        lat, lon = float(r["lat"]), float(r["lon"])
        doc = {
            "format_version": FORMAT_VERSION,
            "registration_number": reg,
            "usi": r["usi"],
            "title": title,
            "structure_type": r["structure_type"],
            "structure_type_label": label,
            "structure_group": structure_group(label),
            "status": r["status"],
            "status_code": r["status_code"],
            "date_constructed": r["date_constructed"],
            "status_history": history.get(reg, []),
            "location": {"lat": round(lat, 5), "lon": round(lon, 5), "city": city, "city_slug": slugify(city),
                         "state_code": st, "state": STATE_NAMES.get(st or "", st), "county_code": r["county_code"],
                         "zip_code": r["zip_code"], "coordinate_type": clean_text(r["coordinate_type_description"])},
            "heights_m": {"overall_above_ground": _num(r["height_agl_m"]),
                          "structure": _num(r["height_structure_m"]),
                          "ground_elevation": _num(r["ground_elevation_m"]),
                          "overall_above_sea_level": _num(r["height_amsl_m"])},
            "faa": {"study_number": r["faa_study_number"], "determination_date": r["date_faa_determination_issued"],
                    "painting_and_lighting": clean_text(r["painting_and_lighting"]),
                    "mark_light_code": r["mark_light_code"]},
            "owner": _owner(r),
            "antennas": antennas.get(reg, []),
            "paths": paths.get(reg, []),
            "asr_record_url": f"{ASR_RECORD_URL}{r['usi']}" if r["usi"] is not None else None,
            "map_url": map_url(lat, lon, reg),
            "license": LICENSE,
            "credit": CREDIT,
        }
        _write(out / "structures" / f"{reg}.json", doc)
        hub = st or NO_STATE
        place = places.setdefault(hub, {"state_code": hub, "state": NO_STATE_NAME if hub == NO_STATE
                                        else STATE_NAMES.get(hub, hub), "cities": {}})
        c = place["cities"].setdefault(slugify(city), {"city": city or "City not given", "city_slug": slugify(city),
                                                       "structures": []})
        c["structures"].append({"registration_number": reg, "title": title, "structure_type_label": label,
                                "height_m": _num(r["height_agl_m"]), "antennas": len(antennas.get(reg, [])),
                                "paths": len(paths.get(reg, []))})

    for st, place in places.items():
        cities = sorted(place["cities"].values(), key=lambda c: c["city_slug"])
        _write(out / "places" / f"{st}.json", {"format_version": FORMAT_VERSION, "state_code": st,
                                              "state": place["state"], "structure_pages": sum(len(c["structures"]) for c in cities),
                                              "cities": cities})
    for key, rows_ in search.items():
        _write(out / "search" / "reg" / f"{key}.json", rows_)

    meta = {
        "format_version": FORMAT_VERSION,
        "snapshot_date": snap,
        "uls_snapshot_date": uls_snap,
        "gate": gate,
        "counts": {"structures": len(structures),
                   "current_structures": gate_counts["current"],
                   "linked_structures": gate_counts["linked"],
                   "structure_pages": len(has_page),
                   "states": len(places),
                   "cities": sum(len(p["cities"]) for p in places.values()),
                   "antennas": sum(len(v) for v in antennas.values()),
                   "path_ends": sum(len(v) for v in paths.values())},
        "states": sorted(({"state_code": st, "state": p["state"],
                           "structure_pages": sum(len(c["structures"]) for c in p["cities"].values())}
                          for st, p in places.items()), key=lambda s: s["state"]),
        "statuses_paged": list(CURRENT_STATUSES),
        "license": LICENSE,
        "credit": CREDIT,
        "sources": SOURCES,
    }
    # The weekly change report, for /changes/: every week up to this export's snapshots.
    from . import site_changes
    index = site_changes.export(gold, Path(uls_gold) if uls_gold and has_uls else None, out, snap,
                                uls_snap if has_uls else None, has_page, LICENSE, CREDIT)
    meta["counts"]["change_weeks"] = len(index["weeks"])
    _write(out / "meta.json", meta)
    return meta
