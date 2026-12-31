from datetime import date

from bankdata.gold import top_holders

D = date


def test_top_holder_sample(q):
    rows = q("select id_rssd, top_holder_rssd, depth, valid_from, valid_to "
             "from '{root}/gold/fact_top_holder.parquet' order by all")
    assert rows == [
        (1001, 2001, 2, D(2005, 3, 1), None),
        (1001, 2002, 1, D(2001, 1, 1), D(2005, 3, 1)),
        (1002, 2003, 1, D(1998, 5, 1), D(2026, 7, 15)),
        (1003, 2003, 1, D(1990, 1, 1), D(2009, 10, 30)),  # the 10-12% non-controlling stake is ignored
        (1004, 2001, 1, D(2026, 3, 1), None),
        (2002, 2001, 1, D(2005, 3, 1), None),
    ]


def test_top_holder_handover_and_two_controllers():
    edges = [
        (20, 10, D(2000, 1, 1), D(2010, 1, 1)),   # 20 controls 10 until 2010
        (30, 10, D(2010, 1, 1), None),            # then 30
        (40, 20, D(2005, 1, 1), None),            # 40 acquires 20 in 2005
        (50, 10, D(2015, 1, 1), D(2016, 1, 1)),   # a second controller for one year
    ]
    rows, cycles = top_holders(edges)
    assert cycles == []
    assert [r for r in rows if r[0] == 10] == [
        (10, 20, 1, D(2000, 1, 1), D(2005, 1, 1)),
        (10, 40, 2, D(2005, 1, 1), D(2010, 1, 1)),
        (10, 30, 1, D(2010, 1, 1), None),
        (10, 50, 1, D(2015, 1, 1), D(2016, 1, 1)),
    ]


def test_top_holder_cycle_is_reported_not_looped():
    rows, cycles = top_holders([(1, 2, D(2000, 1, 1), None), (2, 1, D(2000, 1, 1), None)])
    assert cycles == [1, 2]


def test_reversed_control_in_different_years_is_not_a_cycle():
    # 1 controls 2 in the 1990s; after a reorganisation 2 controls 1. Seen in the 2026-12-04 NIC files.
    edges = [(1, 2, D(1990, 1, 1), D(2000, 1, 1)), (2, 1, D(2005, 1, 1), None), (3, 1, D(1985, 1, 1), D(1995, 1, 1))]
    rows, cycles = top_holders(edges)
    assert cycles == []
    assert rows == [
        (1, 3, 1, D(1985, 1, 1), D(1995, 1, 1)),
        (1, 2, 1, D(2005, 1, 1), None),
        (2, 3, 2, D(1990, 1, 1), D(1995, 1, 1)),
        (2, 1, 1, D(1995, 1, 1), D(2000, 1, 1)),
    ]


def test_cycle_in_one_window_leaves_other_windows_intact():
    # 1 and 2 control each other only in 2003-2004; outside that, 2 is 1's top holder.
    edges = [(2, 1, D(2000, 1, 1), None), (1, 2, D(2003, 1, 1), D(2004, 1, 1))]
    rows, cycles = top_holders(edges)
    assert cycles == [1, 2]

    def tops(node, on):
        return {r[1] for r in rows if r[0] == node and r[3] <= on and (r[4] is None or on < r[4])}

    assert tops(1, D(2001, 6, 1)) == {2}
    assert tops(1, D(2010, 6, 1)) == {2}
    assert tops(2, D(2001, 6, 1)) == set()


def test_entity_change_types(q):
    rows = q("select change_type, id_rssd, column_name, old_value, new_value "
             "from '{root}/gold/fact_entity_change.parquet' order by change_type, id_rssd")
    types = [(r[0], r[1]) for r in rows]
    assert types == [
        ("entity_added", 1004), ("entity_attribute_changed", 1001), ("entity_attribute_changed", 1002),
        ("entity_closed", 1002), ("relationship_added_backdated", 1004), ("relationship_ended", 1002),
        ("relationship_revised", 1003),
    ]
    assert ("relationship_revised", 1003, "pct_equity", "10.0", "12.0") in rows
    assert ("entity_attribute_changed", 1001, "legal_name", "FIRST EXAMPLE BANK",
            "FIRST EXAMPLE BANK, NATIONAL ASSOCIATION") in rows


def test_structure_events_carry_names(q):
    rows = q("select predecessor_name, successor_name, is_failure "
             "from '{root}/gold/fact_structure_event.parquet' order by event_date")
    assert rows == [("FAILED EXAMPLE SAVINGS BANK", "FIRST EXAMPLE BANK, NATIONAL ASSOCIATION", True),
                    ("SECOND EXAMPLE BANK", "FIRST EXAMPLE BANK, NATIONAL ASSOCIATION", False)]


def test_dim_entity_and_dim_date(q):
    assert q("select count(*), count(distinct entity_sk) from '{root}/gold/dim_entity.parquet'") == [(10, 10)]
    assert q("select min(date), max(date) from '{root}/gold/dim_date.parquet'") == [(D(1990, 1, 1), D(2026, 12, 31))]
    assert q("select is_quarter_end from '{root}/gold/dim_date.parquet' where date = '2026-06-30'") == [(True,)]
