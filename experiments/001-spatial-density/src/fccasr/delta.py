"""The weekly delta, summarised: what changed between two consecutive snapshots.

    uv run fccasr --data <data root> delta [<change date>]

Reads the two change facts that ``build`` and ``uls-build`` write into gold,
``<data>/gold/fact_registration_change.parquet`` (structures) and
``<data>/uls/gold/uls_fact_change.parquet`` (licences, locations, antennas,
frequencies and paths), and counts each kind of change for one week: the
latest change date by default. Read-only: it builds, loads and writes nothing.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb


def _files(data_root: Path) -> dict[str, Path]:
    root = Path(data_root)
    return {"asr": root / "gold" / "fact_registration_change.parquet",
            "uls": root / "uls" / "gold" / "uls_fact_change.parquet"}


def _q(path: Path) -> str:
    return "read_parquet('" + str(path).replace("'", "''") + "')"


def summary(data_root: Path, change_date: date | None = None) -> dict:
    """Counts of each change for one change date, and every change date each fact holds."""
    con = duckdb.connect()
    out: dict = {"change_date": None, "weeks": {}, "asr": None, "uls": None, "missing": []}
    present = {}
    for source, path in _files(data_root).items():
        if not path.exists():
            out["missing"].append(str(path))
            continue
        present[source] = path
        out["weeks"][source] = [
            {"change_date": d.isoformat(), "previous_snapshot_date": p.isoformat() if p else None, "rows": n}
            for d, p, n in con.sql(f"select change_date, any_value(previous_snapshot_date), count(*) "
                                   f"from {_q(path)} group by 1 order by 1").fetchall()]
    dates = sorted({w["change_date"] for weeks in out["weeks"].values() for w in weeks})
    if change_date is None:
        if not dates:
            return out  # one snapshot so far: nothing to compare
        change_date = date.fromisoformat(dates[-1])
    out["change_date"] = change_date.isoformat()
    params = {"d": change_date}
    if "asr" in present:
        out["asr"] = dict(con.sql(f"select change_type, count(*) from {_q(present['asr'])} "
                                  "where change_date = $d group by 1 order by 1", params=params).fetchall())
    if "uls" in present:
        p = _q(present["uls"])
        by: dict = {}
        for entity, change_type, n in con.sql(
                f"select entity, change_type, count(*) from {p} where change_date = $d group by 1, 2 order by 1, 2",
                params=params).fetchall():
            by.setdefault(entity, {})[change_type] = n
        fields: dict = {}
        for entity, field, n in con.sql(
                f"""select entity, field, count(*) from (
                        select entity, unnest(string_split(changed_fields, ',')) as field from {p}
                        where change_date = $d and change_type = 'update')
                    group by 1, 2 order by 1, 3 desc, 2""", params=params).fetchall():
            fields.setdefault(entity, {})[field] = n
        statuses = con.sql(
            f"""select coalesce(license_status_before, '-') || '>' || coalesce(license_status_after, '-'), count(*)
                from {p} where change_date = $d and entity = 'licence'
                  and license_status_before is distinct from license_status_after
                group by 1 order by 2 desc, 1""", params=params).fetchall()
        out["uls"] = {"by_entity": by, "updated_fields": fields, "licence_status_moves": dict(statuses)}
    return out
