"""Synthetic ULS licence snapshots for tests, shaped exactly like the FCC files.

Every name, call sign and number is invented. Locations sit on the synthetic
ASR structures in :mod:`fccasr.sample` so the structure link can be tested.

Snapshot 2026-11-22:

* WQAA001 (system id 5001, micro, MG): a two-way microwave link between ASR
  1000001 and ASR 1000002 (written ``01000002`` to test normalisation), one
  dish at each end and a path each way. Licensee is a company with a named
  contact person whose phone and email must stay in bronze.
* WQBB002 (5002, lmpriv, IG): an individual licensee. Location 1 has no ASR
  number and three 65-degree sectors; location 2 cites ASR 1999999, which does
  not exist. One antenna's azimuth is ``abc`` and lands in rejects.
* KCCC003 (5003, cell, CL): one site citing ASR 1000003 but about 925 m from it.

Snapshot 2026-11-29: WQAA001's dish at location 1 turns from 0 to 2 degrees;
KCCC003 is cancelled; WQBB002's contact record arrives with a stray ``|``.
"""

from __future__ import annotations

import zipfile
from datetime import date
from pathlib import Path

from .acquire import register_local
from .layouts import FAMILIES, LAYOUTS, RECORDS

SNAPSHOTS = (date(2026, 11, 22), date(2026, 11, 29))


def line(rt: str, **values) -> str:
    names = [f.name for f in LAYOUTS[rt]]
    unknown = set(values) - set(names)
    if unknown:
        raise KeyError(f"{rt}: unknown fields {sorted(unknown)}")
    values["record_type"] = rt
    return "|".join(str(values.get(n, "")) for n in names)


def _key(usi, call, rt):
    return {"unique_system_identifier": usi, ("callsign" if rt == "PA" else "call_sign"): call}


def hd(usi, call, svc, status="A", **kw):
    base = {"license_status": status, "radio_service_code": svc, "grant_date": "01/15/2020",
            "expired_date": "01/15/2030", "effective_date": "01/15/2020",
            "last_action_date": "01/15/2020", "certifier_first_name": "CASEY",
            "certifier_last_name": "CERTIFIER", "certifier_title": "MANAGER",
            "sex": "F", "white": "Y", "ethnicity": "N", "convicted": "N", "alien": "N"}
    base.update(kw)
    return line("HD", **_key(usi, call, "HD"), **base)


def en(usi, call, etype, name, applicant="C", frn="0000000099", **kw):
    return line("EN", **_key(usi, call, "EN"), entity_type=etype, entity_name=name,
                applicant_type_code=applicant, frn=frn, city="EXAMPLEVILLE", state="KS", **kw)


def lo(usi, call, n, lat, lon, asr="", ltype="F", **kw):
    return line("LO", **_key(usi, call, "LO"), location_number=n, location_type_code=ltype,
                lat_degrees=lat[0], lat_minutes=lat[1], lat_seconds=lat[2], lat_direction="N",
                long_degrees=lon[0], long_minutes=lon[1], long_seconds=lon[2], long_direction="W",
                ground_elevation="300.0", tower_registration_number=asr, location_state="KS", **kw)


def an(usi, call, loc, n, az, bw, gain, **kw):
    return line("AN", **_key(usi, call, "AN"), location_number=loc, antenna_number=n, antenna_type_code="T",
                azimuth=az, beamwidth=bw, gain=gain, height_to_center_raat="50.0", tilt="0.0", **kw)


def fr(usi, call, loc, ant, f, **kw):
    return line("FR", **_key(usi, call, "FR"), location_number=loc, antenna_number=ant,
                frequency_assigned=f, **kw)


def pa(usi, call, n, tx, rx):
    return line("PA", **_key(usi, call, "PA"), path_number=n, transmit_location_number=tx[0],
                transmit_antenna_number=tx[1], receiver_location_number=rx[0], receiver_antenna_number=rx[1],
                path_type_desc="TX")


def em(usi, call, loc, ant, f, code, **kw):
    return line("EM", **_key(usi, call, "EM"), location_number=loc, antenna_number=ant,
                frequency_assigned=f, emission_code=code, **kw)


def families(snapshot: date) -> dict[str, dict[str, list[str]]]:
    first = snapshot == SNAPSHOTS[0]
    a, b, c = (5001, "WQAA001"), (5002, "WQBB002"), (5003, "KCCC003")
    micro = {
        "HD": [hd(*a, "MG")],
        "EN": [en(*a, "L", "EXAMPLE MICROWAVE LLC", phone="5550100", email="noc@example.invalid",
                  street_address="1 EXAMPLE WAY", zip_code="670010000"),
               en(*a, "CL", "JO CONTACT", applicant="I", first_name="JO", last_name="CONTACT",
                  phone="5550101", email="jo@example.invalid", street_address="9 CONTACT ST")],
        "LO": [lo(*a, 1, (38, 0, 0.0), (97, 0, 0.0), asr="1000001", overall_height_of_structure="61.0"),
               lo(*a, 2, (39, 0, 0.0), (97, 0, 0.0), asr="01000002")],
        "AN": [an(*a, 1, 1, "0.0" if first else "2.0", "2.0", "38.0", path_number=1),
               an(*a, 2, 1, "180.0", "2.0", "38.0", path_number=2)],
        "FR": [fr(*a, 1, 1, "6175.00000000", power_erp="1000.000", eirp="60.0"),
               fr(*a, 2, 1, "6425.00000000", power_erp="1000.000", eirp="60.0")],
        "PA": [pa(*a, 1, (1, 1), (2, 1)), pa(*a, 2, (2, 1), (1, 1))],
        "EM": [em(*a, 1, 1, "6175.00000000", "30M0D7W", status_date="2006-06-23 14:59:05.186")],
    }
    b_en = en(*b, "L", "PAT EXAMPLE", applicant="I", frn="0000000098", first_name="PAT", last_name="EXAMPLE",
              phone="5550200", email="pat@example.invalid", street_address="2 EXAMPLE LANE")
    lmpriv = {
        "HD": [hd(*b, "IG")],
        "EN": [b_en] + ([] if first else [en(*b, "CL", "PAT|EXAMPLE", applicant="I", phone="5550201")]),
        "LO": [lo(*b, 1, (38, 30, 0.0), (98, 0, 0.0), asr="n/a"), lo(*b, 2, (38, 40, 0.0), (98, 10, 0.0), asr="1999999")],
        "AN": [an(*b, 1, k + 1, az, "65.0", "15.0") for k, az in enumerate(("0.0", "120.0", "240.0"))]
              + [an(*b, 2, 1, "abc", "65.0", "15.0")],
        "FR": [fr(*b, 1, k, "460.12500000", power_erp="100.000") for k in (1, 2, 3)]
              + [fr(*b, 1, 1, "465.12500000", power_erp="50.000")],
        "PA": [], "EM": [],
    }
    cell = {
        "HD": [hd(*c, "CL", status="A" if first else "C",
                  cancellation_date="" if first else "11/25/2026")],
        "EN": [en(*c, "L", "EXAMPLE CELLULAR CO")],
        "LO": [lo(*c, 1, (40, 0, 30.0), (97, 0, 0.0), asr="1000003")],
        "AN": [an(*c, 1, 1, "90.0", "90.0", "16.0", maximum_erp="500.000")],
        "FR": [fr(*c, 1, 1, "880.02000000", power_erp="500.000")],
        "PA": [], "EM": [],
    }
    return {"micro": micro, "lmpriv": lmpriv, "cell": cell}


def _zip(path: Path, members: dict[str, list[str]]) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for rt in RECORDS:
            if rt in members:
                zf.writestr(f"{rt}.dat", "".join(r + "\r\n" for r in members[rt]))
        zf.writestr("CO.dat", "")  # a record type we do not ingest, to test the report


def write_sample(uls_raw_root: Path) -> list[Path]:
    """Write both sample snapshots under ``uls_raw_root`` (``<data>/uls/raw``) with manifests."""
    dirs = []
    for snap in SNAPSHOTS:
        d = Path(uls_raw_root) / snap.isoformat()
        d.mkdir(parents=True, exist_ok=True)
        for fam, members in families(snap).items():
            _zip(d / FAMILIES[fam], members)
        register_local(d, snap)
        dirs.append(d)
    return dirs
