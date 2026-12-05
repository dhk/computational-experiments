from datetime import date

import pyarrow.parquet as pq
import pytest

from bankdata import scd2
from bankdata.silver import ENTITY_SPEC


def test_entity_history_versions(q):
    rows = q("select id_rssd, legal_name, status, valid_from, valid_to, is_current "
             "from '{root}/silver/entity_history_scd2.parquet' where id_rssd in (1001, 1002) order by all")
    june, aug = date(2026, 6, 30), date(2026, 8, 12)
    assert rows == [
        (1001, "FIRST EXAMPLE BANK", "active", june, aug, False),
        (1001, "FIRST EXAMPLE BANK, NATIONAL ASSOCIATION", "active", aug, None, True),
        (1002, "SECOND EXAMPLE BANK", "active", june, aug, False),
        (1002, "SECOND EXAMPLE BANK", "closed", aug, None, True),
    ]


def test_merge_is_idempotent_and_refuses_older(root):
    hist = pq.read_table(root / "silver" / "entity_history_scd2.parquet")
    snap = pq.read_table(root / "silver" / "entity" / "2026-08-12.parquet")
    assert scd2.merge(ENTITY_SPEC, hist, snap, date(2026, 8, 12)) is hist
    with pytest.raises(ValueError, match="older"):
        scd2.merge(ENTITY_SPEC, hist, snap, date(2026, 7, 1))
