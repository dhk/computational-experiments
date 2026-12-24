from datetime import date

import pyarrow as pa
import pytest

from ndcx import scd2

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


FOLDED = scd2.SCD2Spec(name="owner", key=("reg",), tracked=("name",), carried=("note",), fold=("name",))


def test_folded_names_differing_in_case_or_spacing_keep_one_version():
    h = scd2.merge(FOLDED, None, snap([("A", "Celltrion, Inc.")]), D1)
    h = scd2.merge(FOLDED, h, snap([("A", "CELLTRION,  INC. ")]), D2)
    assert rows(h) == [("A", "Celltrion, Inc.", D1, None, True)]  # the opening spelling stays
    h = scd2.merge(FOLDED, h, snap([("A", "Celltrion Healthcare")]), D3)
    assert rows(h, "name", "valid_from", "valid_to") == [
        ("Celltrion Healthcare", D3, None), ("Celltrion, Inc.", D1, D3)]


def test_a_history_written_before_folding_is_rehashed_not_reopened():
    h = scd2.merge(SPEC, None, snap([("A", "Celltrion, Inc.")]), D1)  # unfolded hash
    h = scd2.merge(FOLDED, h, snap([("A", "CELLTRION, INC.")]), D2)
    assert rows(h) == [("A", "Celltrion, Inc.", D1, None, True)]


def test_fold_columns_must_be_tracked():
    with pytest.raises(ValueError, match="fold"):
        scd2.SCD2Spec(name="owner", key=("reg",), tracked=("name",), fold=("note",))
