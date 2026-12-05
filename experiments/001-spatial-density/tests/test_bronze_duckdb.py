"""write_member_duckdb must produce exactly what write_member does."""

from datetime import date

import pyarrow.parquet as pq
import pytest

from fccasr.bronze import Suppressions, write_member, write_member_duckdb
from fccasr.uls.bronze import KEY_ALIASES, ULSSuppressions
from fccasr.uls.layouts import LAYOUTS as ULS_LAYOUTS

SNAP = date(2026, 11, 29)


def _shape(t):
    """Names and types; DuckDB marks every column optional, pyarrow kept the lineage ones required."""
    return [(f.name, f.type) for f in t.schema]


def _both(tmp_path, lines, rt, sup_old, sup_new, layout=None, aliases=None):
    a, b = tmp_path / "old.parquet", tmp_path / "new.parquet"
    s1 = write_member(list(lines), "fam", rt, SNAP, "abc", a, sup_old, layout)
    s2 = write_member_duckdb(list(lines), "fam", rt, SNAP, "abc", b, sup_new, layout, aliases)
    return s1, s2, pq.read_table(a), pq.read_table(b)


def test_matches_on_awkward_input(tmp_path):
    lines = [
        b"stray line before any record\n",
        b"RA|1|A0000001|x|y\r\n",
        b"remark continues here\n",
        b"RA|2|A0000002\n",                                   # short
        b"RA|3|A0000003|" + "café".encode("latin-1") + b"|z|" + b"|".join([b"e"] * 50) + b"\n",  # Latin-1, long
        b"RA|N|F|R| SUPPRESSME\t|q\n",                       # suppressed by identifier, with whitespace
        b"RA|5|O'Brien||\n",                                  # quote, empty fields
        b"\n",                                                # trailing blank: a continuation, as before
    ]
    sup = Suppressions.load(None)
    sup.values["unique_system_identifier"] = {"SUPPRESSME"}
    s1, s2, t1, t2 = _both(tmp_path, lines, "RA", sup, sup)
    assert s1 == s2
    assert s1["suppressed"] == 1 and s1["short_rows"] >= 1 and s1["long_rows"] == 1
    assert s1["continuation_lines"] == 2 and s1["orphan_lines"] == 1 and s1["latin1_lines"] == 1
    assert _shape(t1) == _shape(t2)
    assert t1.to_pylist() == t2.to_pylist()


def test_matches_empty(tmp_path):
    s1, s2, t1, t2 = _both(tmp_path, [], "RA", Suppressions.load(None), Suppressions.load(None))
    assert s1 == s2 and t1.num_rows == t2.num_rows == 0 and _shape(t1) == _shape(t2)


@pytest.mark.parametrize("rt,col", [("HD", "call_sign"), ("PA", "callsign")])
def test_uls_call_sign_suppression(tmp_path, rt, col):
    layout = ULS_LAYOUTS[rt]
    names = [f.name for f in layout]
    i = names.index(col)

    def rec(cs, sid):
        vals = [""] * len(names)
        vals[0], vals[1], vals[i] = rt, sid, cs
        return ("|".join(vals) + "\n").encode()

    lines = [rec("WQAA001", "1"), rec("WQAA002", "2"), rec("WQAA003", "3")]
    sup = ULSSuppressions({"call_sign": {"WQAA002"}, "unique_system_identifier": set()})
    s1, s2, t1, t2 = _both(tmp_path, lines, rt, sup, sup, layout, KEY_ALIASES)
    assert s1 == s2 and s1["suppressed"] == 1
    assert t1.to_pylist() == t2.to_pylist()
    assert "WQAA002" not in t2.column(col).to_pylist()
