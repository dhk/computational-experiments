from datetime import date
from pathlib import Path

import pyarrow as pa
import pytest

from fccasr import scd2

SPEC = scd2.SCD2Spec(name="owner", key=("reg",), tracked=("name",), carried=("note",))
D1, D2, D3 = date(2026, 1, 4), date(2026, 1, 11), date(2026, 1, 18)


def snap(rows):
    return pa.table({"reg": [r[0] for r in rows], "name": [r[1] for r in rows],
                     "note": [r[2] if len(r) > 2 else None for r in rows]})


def rows(h, *cols):
    cols = cols or ("reg", "name", "valid_from", "valid_to", "is_current")
    return sorted(tuple(r[c] for c in cols) for r in h.to_pylist())


def test_insert_change_delete_and_reappear():
    h = scd2.merge(SPEC, None, snap([("A", "x"), ("B", "y")]), D1)
    h = scd2.merge(SPEC, h, snap([("A", "x2")]), D2)          # A changes, B disappears
    h = scd2.merge(SPEC, h, snap([("A", "x2"), ("B", "y")]), D3)  # B comes back
    assert rows(h) == [
        ("A", "x", D1, D2, False), ("A", "x2", D2, None, True),
        ("B", "y", D1, D2, False), ("B", "y", D3, None, True),
    ]
    assert scd2.merged_snapshots(h) == [d.isoformat() for d in (D1, D2, D3)]


def test_unchanged_keys_keep_their_version_and_key():
    h1 = scd2.merge(SPEC, None, snap([("A", "x")]), D1)
    h2 = scd2.merge(SPEC, h1, snap([("A", "x")]), D2)
    assert rows(h2) == [("A", "x", D1, None, True)]
    assert h2.column("owner_sk").to_pylist() == h1.column("owner_sk").to_pylist()


def test_carried_attributes_do_not_open_versions():
    h = scd2.merge(SPEC, None, snap([("A", "x", "first")]), D1)
    h = scd2.merge(SPEC, h, snap([("A", "x", "second")]), D2)
    assert rows(h, "name", "note", "valid_from") == [("x", "first", D1)]


def test_null_to_value_is_a_change():
    h = scd2.merge(SPEC, None, snap([("A", None)]), D1)
    h = scd2.merge(SPEC, h, snap([("A", "x")]), D2)
    assert len(h) == 2


def test_rerunning_the_last_snapshot_is_a_no_op_and_older_is_refused():
    h = scd2.merge(SPEC, None, snap([("A", "x")]), D2)
    assert scd2.merge(SPEC, h, snap([("A", "changed")]), D2) is h
    with pytest.raises(ValueError, match="older"):
        scd2.merge(SPEC, h, snap([("A", "x")]), D1)


def test_duplicate_keys_are_refused():
    with pytest.raises(ValueError, match="duplicate"):
        scd2.merge(SPEC, None, snap([("A", "x"), ("A", "y")]), D1)


def test_surrogate_keys_are_unique_and_stable():
    h = scd2.merge(SPEC, None, snap([("A", "x"), ("B", "y")]), D1)
    h = scd2.merge(SPEC, h, snap([("A", "z"), ("B", "y")]), D2)
    sks = h.column("owner_sk").to_pylist()
    assert len(set(sks)) == len(sks)
    again = scd2.merge(SPEC, scd2.merge(SPEC, None, snap([("A", "x"), ("B", "y")]), D1),
                       snap([("A", "z"), ("B", "y")]), D2)
    assert sorted(again.column("owner_sk").to_pylist()) == sorted(sks)


def events(rows_):
    return pa.table({"reg": [r[0] for r in rows_], "name": [r[1] for r in rows_],
                     "note": [None] * len(rows_), "event_date": [r[2] for r in rows_],
                     "ord": list(range(len(rows_)))})


def test_seed_prepends_history_up_to_first_observation():
    h = scd2.merge(SPEC, None, snap([("A", "now")]), D2)
    ev = events([("A", "first", date(2010, 1, 1)), ("A", "first", date(2011, 1, 1)),  # collapses
                 ("A", "second", date(2015, 1, 1)), ("A", "later", D3)])           # after D2: ignored
    h = scd2.seed_from_events(SPEC, h, ev, "backfill", "ord")
    assert rows(h, "name", "valid_from", "valid_to", "history_source") == [
        ("first", date(2010, 1, 1), date(2015, 1, 1), "backfill"),
        ("now", D2, None, "observed"),
        ("second", date(2015, 1, 1), D2, "backfill"),
    ]
    again = scd2.seed_from_events(SPEC, h, ev, "backfill", "ord")
    assert rows(again) == rows(h)


def test_seed_for_key_never_observed_ends_at_first_snapshot():
    h = scd2.merge(SPEC, None, snap([("A", "now")]), D2)
    h = scd2.seed_from_events(SPEC, h, events([("Z", "gone", date(2012, 1, 1))]), "backfill")
    assert ("Z", "gone", date(2012, 1, 1), D2, False) in rows(h)


def test_as_of():
    h = scd2.merge(SPEC, None, snap([("A", "x")]), D1)
    h = scd2.merge(SPEC, h, snap([("A", "y")]), D2)
    assert scd2.as_of(h, D1).column("name").to_pylist() == ["x"]
    assert scd2.as_of(h, D2).column("name").to_pylist() == ["y"]
    assert scd2.as_of(h, date(2025, 1, 1)).num_rows == 0


# merge_file: the on-disk merge must give the same rows as merge, in less memory.

FSPEC = scd2.SCD2Spec(name="freq", key=("usi", "seq"), nullable_key=("seq",), tracked=("power",), carried=("call",))
WEEKS = [  # insert, change, delete, reappear, carried-only change, null key part, null to value
    (D1, [(1, 1, 5.0, "A"), (1, None, 6.0, "A"), (2, 1, None, "B"), (3, 1, 1.0, "C")]),
    (D2, [(1, 1, 5.0, "A2"), (1, None, 7.0, "A"), (2, 1, 2.0, "B"), (4, 1, 1.0, "D")]),
    (D3, [(1, 1, 5.0, "A2"), (1, None, 7.0, "A"), (3, 1, 1.0, "C"), (4, 1, 9.0, "D")]),
]


def _fsnap(rs):
    return pa.table({"usi": pa.array([r[0] for r in rs], pa.int64()), "seq": pa.array([r[1] for r in rs], pa.int32()),
                     "power": pa.array([r[2] for r in rs], pa.float64()), "call": [r[3] for r in rs]})


def _file_history(tmp_path, weeks, con=None):
    import duckdb
    con = con or duckdb.connect()
    path = tmp_path / "freq_history.parquet"
    for d, rs in weeks:
        con.register("s", _fsnap(rs))
        scd2.merge_file(con, FSPEC, "s", path, d)
    return path


def _all(t):
    return sorted(t.to_pylist(), key=lambda r: (r["usi"], r["seq"] if r["seq"] is not None else -1, r["valid_from"]))


def test_merge_file_matches_merge(tmp_path):
    import pyarrow.parquet as pq
    h = None
    for d, rs in WEEKS:
        h = scd2.merge(FSPEC, h, _fsnap(rs), d)
    on_disk = pq.read_table(_file_history(tmp_path, WEEKS))
    assert _all(on_disk) == _all(h)
    assert on_disk.schema.remove_metadata() == h.schema.remove_metadata()
    assert scd2.merged_snapshots_of(tmp_path / "freq_history.parquet") == scd2.merged_snapshots(h)
    assert not (tmp_path / "freq_history.parquet.tmp").exists()


def test_staged_histories_swap_in_together_or_not_at_all(tmp_path):
    import duckdb
    import pyarrow.parquet as pq
    con = duckdb.connect()
    a, b = tmp_path / "a.parquet", tmp_path / "b.parquet"
    for path in (a, b):
        con.register("s", _fsnap(WEEKS[0][1]))
        scd2.merge_file(con, FSPEC, "s", path, D1)
    before = {p: pq.read_table(p) for p in (a, b)}

    staged = []
    con.register("s", _fsnap(WEEKS[1][1]))
    scd2.merge_file(con, FSPEC, "s", a, D2, staged=staged)
    assert pq.read_table(a).equals(before[a])  # staged, not yet swapped in
    con.register("s", _fsnap(WEEKS[1][1] + [WEEKS[1][1][0]]))  # a duplicate key fails the second merge
    with pytest.raises(ValueError, match="duplicate"):
        scd2.merge_file(con, FSPEC, "s", b, D2, staged=staged)
    scd2.discard(staged)
    assert all(pq.read_table(p).equals(before[p]) for p in (a, b))
    assert not list(tmp_path.glob("*.tmp"))

    for path in (a, b):
        con.register("s", _fsnap(WEEKS[1][1]))
        scd2.merge_file(con, FSPEC, "s", path, D2, staged=staged)
    scd2.commit(staged)
    assert scd2.merged_snapshots_of(a) == scd2.merged_snapshots_of(b) == [D1.isoformat(), D2.isoformat()]


def test_merge_file_rerun_after_a_partial_build_finishes_the_rest(tmp_path):
    """A build that stopped after some histories took a snapshot resumes: the done ones are no-ops."""
    import duckdb
    import pyarrow.parquet as pq
    con = duckdb.connect()
    path = _file_history(tmp_path, WEEKS[:2], con)
    done = pq.read_table(path)
    con.register("s", _fsnap(WEEKS[1][1]))
    staged = []
    assert scd2.merge_file(con, FSPEC, "s", path, D2, staged=staged) == len(done)
    assert staged == [] and pq.read_table(path).equals(done)


def test_merge_file_runs_under_a_memory_limit(tmp_path):
    """A guard that the weekly merge spills instead of holding the history in memory.

    The evidence for the split is a synthetic copy of the ULS frequency file (PR
    description): one statement needed about 5.5 GB for a 7.5M-row history, the
    split one runs in 400 MB. At this test's size DuckDB's fixed overheads dominate,
    so it only checks that 400k keys merge, nearly all changed, under 192 MB.
    """
    import duckdb
    con = duckdb.connect()
    con.execute(f"set temp_directory = '{tmp_path / 'spill'}'")
    con.execute("set threads = 2")
    path = tmp_path / "freq_history.parquet"
    week = """select (g // 3)::bigint as usi, (g % 3)::int as seq,
                     (hash(g, {w}) % {mod})::double as power, 'WQ' || (g // 3) as call
              from range(400000) t(g)"""
    for d in (D1, D2):
        con.sql(f"create or replace table s as {week.format(w=1, mod=1000)}")
        scd2.merge_file(con, FSPEC, "s", path, d)
    con.execute("set memory_limit = '192MB'")
    con.sql(f"create or replace table s as {week.format(w=3, mod=1000)}")  # almost every key changes
    assert scd2.merge_file(con, FSPEC, "s", path, D3) > 790000


def test_commit_undoes_earlier_swaps_when_a_later_one_fails(tmp_path, monkeypatch):
    import duckdb
    import pyarrow.parquet as pq
    con = duckdb.connect()
    a, b = tmp_path / "a.parquet", tmp_path / "b.parquet"
    for path in (a, b):
        con.register("s", _fsnap(WEEKS[0][1]))
        scd2.merge_file(con, FSPEC, "s", path, D1)
    before = {p: pq.read_table(p) for p in (a, b)}
    staged = []
    for path in (a, b):
        con.register("s", _fsnap(WEEKS[1][1]))
        scd2.merge_file(con, FSPEC, "s", path, D2, staged=staged)

    real_replace, calls = type(a).replace, []

    def flaky(self, target):
        calls.append(self.name)
        if self.name == "b.parquet.tmp":
            raise OSError("disk full")
        return real_replace(self, target)

    monkeypatch.setattr(type(a), "replace", flaky)
    with pytest.raises(OSError, match="disk full"):
        scd2.commit(staged)
    monkeypatch.undo()
    assert "a.parquet.tmp" in calls  # a was swapped before b failed
    assert all(pq.read_table(p).equals(before[p]) for p in (a, b))
    assert sorted(f.name for f in tmp_path.iterdir()) == ["a.parquet", "b.parquet"]


def test_a_killed_swap_never_leaves_a_history_missing(tmp_path, monkeypatch):
    """Codex review: if the old file were moved aside before the swap, a kill in between
    would leave only ``.prev`` and a rerun would start the history again from empty.
    The history file must exist at every step, and a ``.prev`` left by a killed run
    must not get in the way of the next one."""
    import duckdb
    con = duckdb.connect()
    path = _file_history(tmp_path, WEEKS[:1], con)
    path.with_suffix(".parquet.prev").write_bytes(b"left by a killed run")
    staged = []
    con.register("s", _fsnap(WEEKS[1][1]))
    scd2.merge_file(con, FSPEC, "s", path, D2, staged=staged)

    real_replace, seen = type(path).replace, []

    def watched(self, target):
        seen.append(Path(target).exists())  # the history is there right up to the one-step swap
        return real_replace(self, target)

    monkeypatch.setattr(type(path), "replace", watched)
    scd2.commit(staged)
    monkeypatch.undo()
    assert seen == [True]
    assert scd2.merged_snapshots_of(path) == [D1.isoformat(), D2.isoformat()]
    assert sorted(f.name for f in tmp_path.iterdir()) == ["freq_history.parquet"]
