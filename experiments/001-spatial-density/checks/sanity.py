"""Post-rebuild sanity counts for the gold tables, before anything is loaded or published.

    uv run python checks/sanity.py --data <data root>

Read-only. Prints counts only, never a name, address or other value. Exits 1 if a
check that must be zero is not:

* names_left: owner or licensee names where the type is Individual or not given
  (DHK's rule, PR 44 and PR 53). Same predicates as huggingface/stage_gold.py.
* contact_names_left: owner or licensee names that hold an email, a phone number or
  a PO box (#64, fccasr/contact.py).
* missing_links: rows with no FCC record link (asr_record_url, uls_record_url).
* bearing_ge_360: microwave path bearings of 360 or more (#62 keeps them in [0, 360)).
* bad_coordinates: gold latitudes outside [-90, 90] or longitudes outside [-180, 180]
  (#61 nulls them in the shared pipeline).

It also prints, for the record, the snapshot dates, every gold table's row count,
the antenna azimuth split by azimuth_code (#62), and the rejects counts.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import duckdb

from fccasr import contact

ASR_GOLD = ("dim_date", "dim_structure", "dim_owner", "dim_status",
            "fact_registration_snapshot", "fact_registration_change")
ULS_GOLD = ("uls_dim_licence", "uls_bridge_structure_location", "uls_fact_antenna_snapshot",
            "uls_fact_microwave_path")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", type=Path, required=True)
    a = ap.parse_args()
    files = {t: a.data / "gold" / f"{t}.parquet" for t in ASR_GOLD}
    files |= {t: a.data / "uls" / "gold" / f"{t}.parquet" for t in ULS_GOLD}
    if missing := [str(p) for p in files.values() if not p.exists()]:
        sys.exit("missing gold files:\n  " + "\n  ".join(missing))

    con = duckdb.connect()
    for t, p in files.items():
        con.sql(f"create view {t} as select * from read_parquet('{p}')")

    def one(sql: str):
        return con.sql(sql).fetchone()[0]

    must_be_zero = {
        "names_left asr (dim_owner)": """select count(*) from dim_owner where entity_name is not null
            and (nullif(upper(trim(entity_type_code)), '') is null or upper(trim(entity_type_code)) = 'I')""",
        "names_left uls (uls_dim_licence)": """select count(*) from uls_dim_licence where licensee_name is not null
            and (nullif(upper(trim(licensee_applicant_type_code)), '') is null
                 or upper(trim(licensee_applicant_type_code)) = 'I')""",
        "contact_names_left asr (dim_owner)":
            f"select count(*) from dim_owner where {contact.holds_contact('entity_name')}",
        "contact_names_left uls (uls_dim_licence)":
            f"select count(*) from uls_dim_licence where {contact.holds_contact('licensee_name')}",
        "missing_links asr (dim_structure)": "select count(*) from dim_structure where asr_record_url is null",
        "missing_links uls (uls_dim_licence)": "select count(*) from uls_dim_licence where uls_record_url is null",
        "bearing_ge_360 (uls_fact_microwave_path)":
            "select count(*) from uls_fact_microwave_path where bearing_deg >= 360",
        "bad_coordinates asr (fact_registration_snapshot)": """select count(*) from fact_registration_snapshot
            where not (latitude between -90 and 90) or not (longitude between -180 and 180)""",
        "bad_coordinates uls (uls_fact_antenna_snapshot)": """select count(*) from uls_fact_antenna_snapshot
            where not (latitude between -90 and 90) or not (longitude between -180 and 180)""",
        "bad_coordinates uls (uls_fact_microwave_path)": """select count(*) from uls_fact_microwave_path
            where not (transmit_latitude between -90 and 90) or not (transmit_longitude between -180 and 180)
               or not (receiver_latitude between -90 and 90) or not (receiver_longitude between -180 and 180)""",
    }
    bad = 0
    print("== must be zero")
    for name, sql in must_be_zero.items():
        n = one(sql)
        bad += n != 0
        print(f"{name:<52} {n:>12,}  {'ok' if n == 0 else 'NOT ZERO'}")

    print("\n== snapshots")
    print(f"{'asr (fact_registration_snapshot)':<52} {one('select max(snapshot_date) from fact_registration_snapshot')}")
    print(f"{'uls (uls_fact_antenna_snapshot)':<52} {one('select max(snapshot_date) from uls_fact_antenna_snapshot')}")

    print("\n== gold row counts")
    for t in files:
        print(f"{t:<52} {one(f'select count(*) from {t}'):>12,}")

    print("\n== antenna azimuth split, latest snapshot (#62)")
    for code, n in con.sql("""select coalesce(azimuth_code, '(null)'), count(*) from uls_fact_antenna_snapshot
                              where snapshot_date = (select max(snapshot_date) from uls_fact_antenna_snapshot)
                              group by 1 order by 2 desc""").fetchall():
        print(f"{code:<52} {n:>12,}")

    print("\n== rejects, per snapshot")
    for label, root in (("asr rejects", a.data / "silver" / "rejects"),
                        ("uls rejects", a.data / "uls" / "silver" / "uls_rejects")):
        for snap in sorted(p for p in root.glob("*/data.parquet")) if root.is_dir() else []:
            print(f"{label + ' ' + snap.parent.name:<52} {one(f'select count(*) from read_parquet({chr(39)}{snap}{chr(39)})'):>12,}")

    print(f"\n{'ok' if not bad else 'STOP'}: {len(must_be_zero) - bad} of {len(must_be_zero)} must-be-zero checks pass")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
