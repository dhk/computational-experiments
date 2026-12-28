"""ULS bronze: every field of the licence record types used, as delivered, with lineage.

Each ``XX.dat`` member of each family zip becomes
``<bronze_root>/uls_<xx>/<snapshot_date>/<family>.parquet``, so one table per
record type spans every family and ``_source_family`` says which zip a row came
from. Parsing follows the ASR bronze parser: continuation lines, short and long
records and Latin-1 bytes are handled and counted the same way, but fields are
split in DuckDB (:func:`fccasr.bronze.write_member_duckdb`), because the licence
files are far larger than the ASR ones.

Bronze holds licensees' and contacts' addresses, phone numbers and email
addresses, certifiers' names, and the voluntary demographic answers on the
licence header. It stays private; silver drops all of that.
"""

from __future__ import annotations

import zipfile
from datetime import date
from pathlib import Path

from .. import memtrace
from ..bronze import Suppressions, write_member_duckdb
from .layouts import FAMILIES, LAYOUTS, RECORDS, table_name

SUPPRESSION_KEYS = ("call_sign", "unique_system_identifier")
KEY_ALIASES = {"call_sign": "callsign"}  # PA spells it callsign


class ULSSuppressions(Suppressions):
    """Licences removed from every layer on request, by call sign or ULS system identifier.

    ULS system identifiers are a different number space from ASR's, so ULS uses
    its own file (``data/uls_suppressions.csv``, columns ``key,value``).
    """

    @classmethod
    def load(cls, path, keys=SUPPRESSION_KEYS) -> ULSSuppressions:
        base = Suppressions.load(path, keys)
        return cls(base.values)

    def hit(self, record: dict) -> bool:
        if "call_sign" not in record and "callsign" in record:  # PA spells it callsign
            record = {**record, "call_sign": record["callsign"]}
        return super().hit(record)


def bronze_path(bronze_root: Path, record_type: str, snap: date, family: str) -> Path:
    return Path(bronze_root) / table_name(record_type) / snap.isoformat() / f"{family}.parquet"


def build_bronze(snap_dir: Path, bronze_root: Path, snapshot_date: date, manifest: dict | None = None,
                 suppressions: Suppressions | None = None) -> dict:
    """Parse every family zip present in ``snap_dir``. Returns per family and table stats."""
    suppressions = suppressions or ULSSuppressions({k: set() for k in SUPPRESSION_KEYS})
    report: dict[str, dict] = {}
    for family, zname in FAMILIES.items():
        zpath = Path(snap_dir) / zname
        if not zpath.exists():
            continue
        sha = ((manifest or {}).get("files", {}).get(family) or {}).get("sha256")
        with zipfile.ZipFile(zpath) as zf:
            members = {Path(m).name.upper(): m for m in zf.namelist()}
            expected = {f"{rt}.DAT" for rt in RECORDS}
            report[f"{family}:members_not_ingested"] = sorted(set(members) - expected)
            for rt in RECORDS:
                out = bronze_path(bronze_root, rt, snapshot_date, family)
                key = f"{family}:{table_name(rt)}"
                member = members.get(f"{rt}.DAT")
                if member is None:
                    report[key] = {"missing": True}
                    write_member_duckdb([], family, rt, snapshot_date, sha, out, suppressions, LAYOUTS[rt],
                                        KEY_ALIASES)
                    continue
                with zf.open(member) as fh, memtrace.step(key):
                    report[key] = write_member_duckdb(fh, family, rt, snapshot_date, sha, out, suppressions,
                                                      LAYOUTS[rt], KEY_ALIASES, temp_dir=out.parent)
    return report
