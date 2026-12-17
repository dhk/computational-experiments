"""Synthetic ASR snapshots for tests and DDL generation.

All names, numbers and addresses are invented. Layouts follow
:data:`fccasr.schema.LAYOUTS`; dates use mm/dd/yyyy.

Snapshot 2026-11-22: registrations 1000001 (corporation, constructed),
1000002 (individual, granted, two array positions), 1000003 (constructed).
Snapshot 2026-11-29: 1000001 moves about 30 m and its owner's phone changes
(contact details only, so no new owner version), 1000002 becomes constructed,
15 m taller, and its owner moves town, 1000003 disappears, 1000004 appears with a
representative record whose name holds a stray ``|`` (too many fields).
The applications file carries two earlier owners of 1000001 for backfill.
"""

from __future__ import annotations

import zipfile
from datetime import date
from pathlib import Path

from .acquire import register_local
from .schema import FAMILIES, LAYOUTS

SNAPSHOTS = (date(2026, 11, 22), date(2026, 11, 29))


def line(rt: str, **values) -> str:
    names = [f.name for f in LAYOUTS[rt]]
    unknown = set(values) - set(names)
    if unknown:
        raise KeyError(f"{rt}: unknown fields {sorted(unknown)}")
    values["record_type"] = rt
    return "|".join(str(values.get(n, "")) for n in names)


def _ra(reg, usi, status, **kw):
    base = dict(content_indicator="REG", registration_number=reg, unique_system_identifier=usi,
                status_code=status, date_entered="01/05/2010", archive_flag_code="C", version=1,
                structure_city="EXAMPLEVILLE", structure_state_code="KS", county_code="20001",
                height_of_structure="60.0", ground_elevation="300.0",
                overall_height_above_ground="61.0", overall_height_amsl="361.0", structure_type="TOWER",
                signature_first_name="ALEX", signature_last_name="SIGNER")
    base.update(kw)
    return line("RA", **base)


def _co(reg, usi, lat=(38, 0, 0.0), lon=(97, 0, 0.0), ctype="T", pos=""):
    return line("CO", content_indicator="REG", registration_number=reg, unique_system_identifier=usi,
                coordinate_type=ctype, latitude_degrees=lat[0], latitude_minutes=lat[1],
                latitude_seconds=lat[2], latitude_direction="N",
                longitude_degrees=lon[0], longitude_minutes=lon[1], longitude_seconds=lon[2],
                longitude_direction="W", array_tower_position=pos)


def _en(reg, usi, name, code="C", etype="O", frn="0000000001", **kw):
    kw = {"city": "EXAMPLEVILLE", "state": "KS", **kw}
    return line("EN", content_indicator="REG", registration_number=reg, unique_system_identifier=usi,
                entity_type=etype, entity_type_code=code, entity_name=name, frn=frn, **kw)


def registrations(snapshot: date) -> dict[str, list[str]]:
    first = snapshot == SNAPSHOTS[0]
    ra = [
        _ra("1000001", 101, "C", date_constructed="06/01/2010", date_action="06/02/2010"),
        _ra("1000002", 102, "G" if first else "C", date_action="03/03/2020",
            date_constructed="" if first else "11/25/2026",
            # built taller than filed: a height_change in the weekly delta
            overall_height_above_ground="61.0" if first else "76.0",
            overall_height_amsl="361.0" if first else "376.0",
            date_issued="02/30/2020"),  # impossible date, lands in rejects
    ]
    co = [
        _co("1000001", 101, lat=(38, 0, 0.0) if first else (38, 0, 1.0)),
        _co("1000002", 102, lat=(39, 0, 0.0), ctype="A", pos=2),
        _co("1000002", 102, lat=(39, 0, 30.0), ctype="A", pos=1),
    ]
    en = [
        _en("1000001", 101, "EXAMPLE TOWERS INC", phone="5550110" if first else "5550111",
            internet_address="ops@example.invalid", street_address="1 EXAMPLE WAY"),
        _en("1000001", 101, "EXAMPLE CONSULTING", etype="R"),
        _en("1000002", 102, "PAT EXAMPLE", code="I", frn="0000000003", first_name="PAT", last_name="EXAMPLE",
            phone="5550100" if first else "5550199", internet_address="pat@example.invalid",
            street_address="2 EXAMPLE LANE", zip_code="670010001",
            city="EXAMPLEVILLE" if first else "OTHERTOWN"),
    ]
    re_ = [line("RE", content_indicator="REG", registration_number="1000001", unique_system_identifier=101,
                remark_type="FCC", date_keyed="06/02/2010", sequence_number=1,
                remark_text="First line of a remark\nsecond line after an embedded break")]
    hs = [line("HS", content_indicator="REG", registration_number="1000001", unique_system_identifier=101,
               date="06/02/2010", description="Registration constructed")]
    sc = [line("SC", content_indicator="REG", registration_number="1000001", unique_system_identifier=101,
               date_keyed="06/02/2010", sequence_number=1, remark_text="Special condition text")]
    if first:
        ra.append(_ra("1000003", 103, "C", date_constructed="01/01/2012"))
        co.append(_co("1000003", 103, lat=(40, 0, 0.0)))
        en.append(_en("1000003", 103, "THIRD EXAMPLE LLC", code="L"))
    else:
        ra.append(_ra("1000004", 104, "G", date_action="11/27/2026"))
        co.append(_co("1000004", 104, lat=(41, 0, 0.0), lon=(100, 0, 0.0)))
        en.append(_en("1000004", 104, "FOURTH EXAMPLE CORP", code="", frn="0000000004"))  # entity type not given
        en.append(_en("1000004", 104, "FOURTH|REP LLC", etype="R", phone="5550123"))
    return {"RA": ra, "CO": co, "EN": en, "RE": re_, "HS": hs, "SC": sc}


def applications() -> dict[str, list[str]]:
    def app(usi, reg, purpose, status, action, owner):
        return (
            line("RA", content_indicator="APP", file_number=f"A{usi:07d}", registration_number=reg,
                 unique_system_identifier=usi, application_purpose=purpose, status_code=status,
                 date_action=action),
            line("EN", content_indicator="APP", file_number=f"A{usi:07d}", registration_number=reg,
                 unique_system_identifier=usi, entity_type="O", entity_type_code="C",
                 entity_name=owner, frn="0000000002"),
        )
    rows = [
        app(9001, "1000001", "NE", "G", "01/04/2010", "ORIGINAL OWNER INC"),
        app(9002, "1000001", "OC", "G", "03/01/2015", "OLD TOWER LLC"),
        app(9003, "1000001", "OC", "D", "04/01/2016", "DISMISSED BUYER LLC"),
    ]
    out = {rt: [] for rt in FAMILIES["app"]["records"]}
    for ra, en in rows:
        out["RA"].append(ra)
        out["EN"].append(en)
    return out


def determinations() -> dict[str, list[str]]:
    return {
        "DE": [line("DE", faa_study_number="2010-ACE-1-OE", latitude_degrees=38, latitude_minutes=0,
                    latitude_seconds="0.00", latitude_direction="N", longitude_degrees=97,
                    longitude_minutes=0, longitude_seconds="0.00", longitude_direction="W",
                    height_overall_structure="61.0", faa_date_issued="12/01/2009",
                    business_name="EXAMPLE TOWERS INC", version=1)],
        "DP": [line("DP", faa_study_number="2010-ACE-1-OE", faa_chapter_code="4", specification_option=1)],
        "DR": [line("DR", faa_study_number="2010-ACE-1-OE", date_keyed="12/01/2009", sequence_number=1,
                    remark_text="Determination remark")],
    }


def _zip(path: Path, members: dict[str, list[str]]) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for rt, rows in members.items():
            zf.writestr(f"{rt}.dat", "".join(r + "\r\n" for r in rows))


def write_sample(raw_root: Path) -> list[Path]:
    """Write both sample snapshots under ``raw_root`` with manifests."""
    dirs = []
    for snap in SNAPSHOTS:
        d = Path(raw_root) / snap.isoformat()
        d.mkdir(parents=True, exist_ok=True)
        _zip(d / FAMILIES["reg"]["zip"], registrations(snap))
        if snap == SNAPSHOTS[0]:
            _zip(d / FAMILIES["app"]["zip"], applications())
        _zip(d / FAMILIES["det"]["zip"], determinations())
        register_local(d, snap)
        dirs.append(d)
    return dirs
