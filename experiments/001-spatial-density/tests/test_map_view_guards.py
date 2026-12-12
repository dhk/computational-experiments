"""Issue #63: the BigQuery map views never fail a query, or draw in a wrong place,
because of a bad coordinate, azimuth or beamwidth.

The guard predicates are plain SQL that BigQuery and DuckDB read the same way, so
these tests run them in DuckDB against a malformed fixture.
"""

from __future__ import annotations

import re

import duckdb
import pytest

from fccasr.render import views

NAN, INF = float("nan"), float("inf")

# id, license_status, latitude, longitude, azimuth_code, azimuth_deg, beamwidth, drawn?
ANTENNAS = [
    ("north", "A", 37.78, -122.39, "directional", 0.0, 30.0, True),
    ("east", "A", 37.78, -122.39, "directional", 90.0, 30.0, True),
    ("edges", "A", -90.0, 180.0, "directional", 359.9, 0.5, True),
    ("lat_95", "A", 95.0, -122.39, "directional", 90.0, 30.0, False),
    ("lon_200", "A", 37.78, 200.0, "directional", 90.0, 30.0, False),
    ("lat_null", "A", None, -122.39, "directional", 90.0, 30.0, False),
    ("lon_null", "A", 37.78, None, "directional", 90.0, 30.0, False),
    ("lat_nan", "A", NAN, -122.39, "directional", 90.0, 30.0, False),
    ("lon_inf", "A", 37.78, INF, "directional", 90.0, 30.0, False),
    ("az_999", "A", 37.78, -122.39, "no_fixed_azimuth", None, 30.0, False),
    ("omni", "A", 37.78, -122.39, "omnidirectional", None, 360.0, False),
    ("az_360_deg", "A", 37.78, -122.39, "directional", 360.0, 30.0, False),
    ("az_nan", "A", 37.78, -122.39, "directional", NAN, 30.0, False),
    ("beam_0", "A", 37.78, -122.39, "directional", 90.0, 0.0, False),
    ("beam_360", "A", 37.78, -122.39, "directional", 90.0, 360.0, False),
    ("beam_null", "A", 37.78, -122.39, "directional", 90.0, None, False),
    ("beam_nan", "A", 37.78, -122.39, "directional", 90.0, NAN, False),
    ("expired", "E", 37.78, -122.39, "directional", 90.0, 30.0, False),
]

# id, license_status, transmit lat, lon, receiver lat, lon, drawn?
PATHS = [
    ("good", "A", 37.78, -122.39, 37.80, -122.27, True),
    ("tx_lat_95", "A", 95.0, -122.39, 37.80, -122.27, False),
    ("rx_lon_200", "A", 37.78, -122.39, 37.80, 200.0, False),
    ("tx_lon_null", "A", 37.78, None, 37.80, -122.27, False),
    ("rx_lat_null", "A", 37.78, -122.39, None, -122.27, False),
    ("rx_lat_nan", "A", 37.78, -122.39, NAN, -122.27, False),
    ("tx_lon_inf", "A", 37.78, -INF, 37.80, -122.27, False),
    ("expired", "E", 37.78, -122.39, 37.80, -122.27, False),
]


@pytest.fixture
def con():
    c = duckdb.connect()
    c.execute("create table a (id varchar, license_status varchar, latitude double, longitude double, "
              "azimuth_code varchar, azimuth_deg double, beamwidth double)")
    c.executemany("insert into a values (?, ?, ?, ?, ?, ?, ?)", [r[:-1] for r in ANTENNAS])
    c.execute("create table p (id varchar, license_status varchar, transmit_latitude double, "
              "transmit_longitude double, receiver_latitude double, receiver_longitude double)")
    c.executemany("insert into p values (?, ?, ?, ?, ?, ?)", [r[:-1] for r in PATHS])
    return c


def ids(con, sql):
    return {r[0] for r in con.execute(sql).fetchall()}


def test_wedge_predicate_admits_only_drawable_antennas(con):
    got = ids(con, f"select id from a where {views.beam_wedge_input_predicate()}")
    assert got == {r[0] for r in ANTENNAS if r[-1]}
    # North-facing wedges (the decoded 360 code, azimuth_deg = 0) still render.
    assert "north" in got


def test_wedge_predicate_with_alias(con):
    got = ids(con, f"select x.id from a x where {views.beam_wedge_input_predicate('x')}")
    assert got == {r[0] for r in ANTENNAS if r[-1]}


def test_path_predicate_needs_all_four_endpoints_in_range(con):
    got = ids(con, f"select p.id from p where {views.microwave_path_predicate('p')}")
    assert got == {r[0] for r in PATHS if r[-1]}


def test_tower_position_is_null_for_bad_coordinates(con):
    ok = views.coordinate_ok("t.latitude", "t.longitude")
    rows = dict(con.execute(f"select t.id, case when {ok} then 1 end from a t").fetchall())
    assert rows["north"] == 1 and rows["edges"] == 1
    for bad in ("lat_95", "lon_200", "lat_null", "lon_null", "lat_nan", "lon_inf"):
        assert rows[bad] is None, bad


def test_views_use_the_guards():
    tower = views.tower_map_view_sql("p", "fcc_wireless")
    wedge = views.beam_wedge_view_sql("p", "fcc_wireless")
    path = views.microwave_path_view_sql("p", "fcc_wireless")
    ok = views.coordinate_ok("t.latitude", "t.longitude")
    assert f"case when {ok} then safe.st_geogpoint(t.longitude, t.latitude) end as position" in tower
    assert f"case when {ok} then concat(" in tower
    assert views.beam_wedge_input_predicate() in wedge
    assert "azimuth_code = 'directional'" in wedge and "a.azimuth_deg" in wedge
    assert "a.azimuth," not in wedge and "a.azimuth -" not in wedge
    # A wedge missing an arc point is NULL, not a different shape.
    assert "ignore nulls order by i" in wedge
    assert f"array_length(arc.edge) = {views.WEDGE_STEPS + 1}" in wedge
    assert views.microwave_path_predicate("p") in path


@pytest.mark.parametrize("name", ["tower", "wedge", "path"])
def test_every_geography_constructor_is_safe(name):
    sql = {"tower": views.tower_map_view_sql("p"), "wedge": views.beam_wedge_view_sql("p"),
           "path": views.microwave_path_view_sql("p")}[name]
    calls = re.findall(r"(safe\.)?(st_geogpoint|st_makeline|st_makepolygon)\(", sql, re.IGNORECASE)
    assert calls, "expected geography constructors"
    assert all(prefix for prefix, _ in calls), f"unguarded constructor in {name}: {calls}"


@pytest.mark.parametrize("lat, lon, az, bw", [
    (37.78, -122.39, 0.0, 30.0),     # north-facing
    (37.78, -122.39, 250.0, 60.0),
    (-33.9, 151.2, 120.0, 10.0),
    (64.8, -147.7, 359.0, 2.0),
])
def test_wedge_arc_sql_matches_python_wedge(lat, lon, az, bw):
    expected = views_data_wedge(lat, lon, az, bw)[1:-1]
    got = arc_points(lat, lon, az, bw)
    flat = lambda pts: [v for pt in pts for v in pt]
    assert flat(got) == pytest.approx(flat(expected), abs=1e-9)


def test_wedge_arc_near_the_pole_does_not_raise():
    # 5 km from the north pole, pointing at it: the asin argument can round past 1.
    got = arc_points(90 - 0.0449, 10.0, 0.0, 30.0)
    assert len(got) == views.WEDGE_STEPS + 1
    assert all(-90 <= la <= 90 for _, la in got)


def views_data_wedge(lat, lon, az, bw):
    from fccasr.render import data
    return data.wedge(lat, lon, az, bw, views.WEDGE_KM, views.WEDGE_STEPS)


def arc_points(lat, lon, az, bw):
    import math
    r, steps = 6371.0088, views.WEDGE_STEPS
    rows = duckdb.sql(f"""
        with pts as (
          select i, {math.radians(lat)!r} as lat1, {math.radians(lon)!r} as lon1, {views.WEDGE_KM / r!r} as d,
                 radians({az!r} - {bw!r} / 2 + {bw!r} * i / {steps}) as b
          from range(0, {steps + 1}) t(i)
        ), p2 as (select *, {views.ARC_LAT2_SQL} as lat2 from pts)
        select degrees({views.ARC_LON2_SQL}), degrees(lat2) from p2 order by i
    """).fetchall()
    return [tuple(r) for r in rows]
