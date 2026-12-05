"""Synthetic national-scale tower and beam data, for previewing the viewer.

Nothing here is FCC data. Towers cluster around large US metro areas so the map
has a believable shape; owners are numbered placeholders, never real companies.
The page shows a "synthetic" banner whenever ``meta.synthetic`` is true.
"""

from __future__ import annotations

import math
import random
from datetime import date

import pyarrow as pa

from .data import NOMINAL_NOTE, wedge  # noqa: F401  (wedge re-exported for tests)

# (name, state, latitude, longitude, relative weight): approximate metro centres.
METROS = [
    ("New York", "NY", 40.71, -74.01, 20), ("Los Angeles", "CA", 34.05, -118.24, 13),
    ("Chicago", "IL", 41.88, -87.63, 10), ("Dallas", "TX", 32.78, -96.80, 8),
    ("Houston", "TX", 29.76, -95.37, 7), ("Washington", "DC", 38.91, -77.04, 6),
    ("Philadelphia", "PA", 39.95, -75.17, 6), ("Miami", "FL", 25.76, -80.19, 6),
    ("Atlanta", "GA", 33.75, -84.39, 6), ("Boston", "MA", 42.36, -71.06, 5),
    ("Phoenix", "AZ", 33.45, -112.07, 5), ("San Francisco", "CA", 37.77, -122.42, 5),
    ("Detroit", "MI", 42.33, -83.05, 4), ("Seattle", "WA", 47.61, -122.33, 4),
    ("Minneapolis", "MN", 44.98, -93.27, 4), ("San Diego", "CA", 32.72, -117.16, 3),
    ("Tampa", "FL", 27.95, -82.46, 3), ("Denver", "CO", 39.74, -104.99, 3),
    ("St. Louis", "MO", 38.63, -90.20, 3), ("Baltimore", "MD", 39.29, -76.61, 3),
    ("Charlotte", "NC", 35.23, -80.84, 3), ("Orlando", "FL", 28.54, -81.38, 3),
    ("San Antonio", "TX", 29.42, -98.49, 3), ("Portland", "OR", 45.52, -122.68, 3),
    ("Sacramento", "CA", 38.58, -121.49, 2), ("Pittsburgh", "PA", 40.44, -79.99, 2),
    ("Las Vegas", "NV", 36.17, -115.14, 2), ("Cincinnati", "OH", 39.10, -84.51, 2),
    ("Kansas City", "MO", 39.10, -94.58, 2), ("Columbus", "OH", 39.96, -83.00, 2),
    ("Indianapolis", "IN", 39.77, -86.16, 2), ("Cleveland", "OH", 41.50, -81.69, 2),
    ("Nashville", "TN", 36.16, -86.78, 2), ("Salt Lake City", "UT", 40.76, -111.89, 2),
    ("Oklahoma City", "OK", 35.47, -97.52, 2), ("Memphis", "TN", 35.15, -90.05, 1),
    ("Louisville", "KY", 38.25, -85.76, 1), ("New Orleans", "LA", 29.95, -90.07, 1),
    ("Albuquerque", "NM", 35.08, -106.65, 1), ("Omaha", "NE", 41.26, -95.93, 1),
    ("Boise", "ID", 43.62, -116.21, 1), ("Billings", "MT", 45.78, -108.50, 1),
    ("Fargo", "ND", 46.88, -96.79, 1), ("Sioux Falls", "SD", 43.55, -96.73, 1),
    ("Cheyenne", "WY", 41.14, -104.82, 1), ("Des Moines", "IA", 41.59, -93.62, 1),
    ("Little Rock", "AR", 34.75, -92.29, 1), ("Jackson", "MS", 32.30, -90.18, 1),
    ("Birmingham", "AL", 33.52, -86.80, 1), ("Charleston", "WV", 38.35, -81.63, 1),
    ("Spokane", "WA", 47.66, -117.43, 1), ("Wichita", "KS", 37.69, -97.34, 1),
    ("Raleigh", "NC", 35.78, -78.64, 2), ("Richmond", "VA", 37.54, -77.44, 1),
    ("Buffalo", "NY", 42.89, -78.88, 1), ("Hartford", "CT", 41.77, -72.67, 1),
    ("Portland ME", "ME", 43.66, -70.26, 1), ("Burlington", "VT", 44.48, -73.21, 1),
    ("Columbia", "SC", 34.00, -81.03, 1), ("Jacksonville", "FL", 30.33, -81.66, 2),
    ("Milwaukee", "WI", 43.04, -87.91, 2), ("Austin", "TX", 30.27, -97.74, 2),
    ("El Paso", "TX", 31.76, -106.49, 1), ("Tucson", "AZ", 32.22, -110.97, 1),
    ("Reno", "NV", 39.53, -119.81, 1), ("Fresno", "CA", 36.74, -119.79, 1),
]
TYPES = [("MTOWER", 30), ("GTOWER", 22), ("LTOWER", 14), ("TOWER", 12), ("BANT", 7),
         ("UPOLE", 4), ("TANK", 3), ("POLE", 3), ("3GTA2", 1), ("2TOWER", 1), ("STACK", 1),
         ("SILO", 1), ("B", 1)]
STATUSES = [("C", "Constructed", 80), ("G", "Granted", 8), ("I", "Dismantled", 7),
            ("A", "Canceled", 3), ("T", "Terminated", 2)]
SERVICES = ["Microwave (synthetic)", "Land mobile (synthetic)", "Paging (synthetic)"]


def _pick(rng: random.Random, items):
    total = sum(w for *_, w in items)
    x = rng.uniform(0, total)
    for it in items:
        x -= it[-1]
        if x <= 0:
            return it
    return items[-1]


def towers(n: int = 40000, seed: int = 1) -> pa.Table:
    rng = random.Random(seed)
    owners = [f"Sample Owner {i:03d}" for i in range(1, 401)]
    owner_w = [1 / (i ** 1.1) for i in range(1, 401)]  # a few large owners, a long tail
    rows = []
    for i in range(n):
        name, st, lat0, lon0, _ = _pick(rng, METROS)
        spread = rng.choice((0.15, 0.35, 0.8, 1.6))  # dense core, suburbs, rural fringe
        lat = lat0 + rng.gauss(0, spread)
        lon = lon0 + rng.gauss(0, spread * 1.25)
        code, _w = _pick(rng, TYPES)
        status_code, status, _w = _pick(rng, STATUSES)
        height = max(10.0, min(600.0, rng.lognormvariate(math.log(80), 0.55)))
        rows.append({
            "registration_number": f"9{i:06d}", "latitude": lat, "longitude": lon,
            "height_agl_m": round(height, 1), "structure_type": code, "state": st,
            "city": name.upper(), "owner": rng.choices(owners, owner_w)[0],
            "status_code": status_code, "status": status, "date_constructed": None,
        })
    return pa.Table.from_pylist(rows)


def beams(tower_pack: dict, seed: int = 2) -> dict:
    """Antennas on about a third of standing towers, plus microwave paths between towers."""
    rng = random.Random(seed)
    st_names = tower_pack["dict"]["status"]
    live = [i for i, s in enumerate(tower_pack["st"]) if st_names[s] in ("Constructed", "Granted")]
    lat, lon = tower_pack["lat"], tower_pack["lon"]
    ant = {k: [] for k in ("tower", "site", "lat", "lon", "az", "bw", "gain", "erp", "f", "svc", "call")}
    path = {k: [] for k in ("tower", "site", "lat0", "lon0", "lat1", "lon1", "f", "svc", "call")}
    sites = {"lat": [], "lon": []}
    # Coarse grid so a microwave hop finds a neighbouring tower without an n^2 search.
    grid: dict[tuple[int, int], list[int]] = {}
    for i in live:
        grid.setdefault((int(lat[i] * 2), int(lon[i] * 2)), []).append(i)

    def add(t, az, bw, gain, erp, f, svc, call):
        for k, v in zip(ant, (t, -1, lat[t], lon[t], round(az, 1), bw, gain, erp, f, svc, call)):
            ant[k].append(v)

    n_call = 0
    for t in live:
        if rng.random() > 0.35:
            continue
        n_call += 1
        call = f"SYN{n_call:05d}"
        if rng.random() < 0.6:  # three-sector land mobile site
            base = rng.uniform(0, 120)
            for k in range(3):
                add(t, (base + 120 * k) % 360, 65.0, 15.0, round(rng.uniform(50, 500), 1),
                    round(rng.choice((152.0, 460.0, 851.0)), 3), 1, call)
        else:  # microwave dish pointing at a neighbour
            cell = (int(lat[t] * 2), int(lon[t] * 2))
            near = [j for dy in (-1, 0, 1) for dx in (-1, 0, 1)
                    for j in grid.get((cell[0] + dy, cell[1] + dx), []) if j != t]
            if not near:
                continue
            j = rng.choice(near)
            y = math.sin(math.radians(lon[j] - lon[t])) * math.cos(math.radians(lat[j]))
            x = (math.cos(math.radians(lat[t])) * math.sin(math.radians(lat[j]))
                 - math.sin(math.radians(lat[t])) * math.cos(math.radians(lat[j]))
                 * math.cos(math.radians(lon[j] - lon[t])))
            az = (math.degrees(math.atan2(y, x)) + 360) % 360
            f = round(rng.choice((6175.0, 11245.0, 18000.0)), 3)
            add(t, az, round(rng.uniform(1.0, 3.0), 1), 38.0, None, f, 0, call)
            for k, v in zip(path, (t, -1, lat[t], lon[t], lat[j], lon[j], f, 0, call)):
                path[k].append(v)
    # Licence sites with no ASR structure: rooftops and short poles a few kilometres from a tower,
    # each with one to three antennas, and now and then a microwave hop back to that tower.
    n_ant_on = len(ant["tower"])
    for t in live:
        if rng.random() > 0.25:
            continue
        s = len(sites["lat"])
        slat = round(lat[t] + rng.uniform(-0.06, 0.06), 5)
        slon = round(lon[t] + rng.uniform(-0.06, 0.06), 5)
        sites["lat"].append(slat)
        sites["lon"].append(slon)
        n_call += 1
        call = f"SYN{n_call:05d}"
        base = rng.uniform(0, 360)
        for k in range(rng.randint(1, 3)):
            for key, v in zip(ant, (-1, s, slat, slon, round((base + 120 * k) % 360, 1), 90.0, 12.0,
                                    round(rng.uniform(10, 100), 1), round(rng.choice((460.0, 851.0)), 3), 1, call)):
                ant[key].append(v)
        if rng.random() < 0.1:
            for key, v in zip(path, (-1, s, slat, slon, lat[t], lon[t], 11245.0, 0, call)):
                path[key].append(v)
    n_site_ant = len(ant["tower"]) - n_ant_on
    return {"meta": {"source": "synthetic", "synthetic": True, "note": NOMINAL_NOTE,
                     "antennas_not_on_a_structure": n_site_ant,
                     "paths_not_on_a_structure": sum(t < 0 for t in path["tower"]), "sites": len(sites["lat"])},
            "dict": {"svc": SERVICES}, "sites": sites, "ant": ant, "path": path}


DEMO_SNAPSHOT = date(2026, 11, 29)
