"""Synthetic NIC files for tests and demos. Every entity and number here is made up.

Two snapshots, laid out the way the real download is (five zips, one CSV each):

* 2026-06-30: a bank (1001) owned by a mid-tier holding company (2002) that a
  top-tier holding company (2001) has owned since 2005; a second bank (1002)
  owned by a family holding company (2003); a savings bank (1003) that failed in
  2009; one branch (3001).
* 2026-08-12: 1001 changes its legal name, 1002 merges into 1001 on 2026-07-15
  (closed, relationship ended), a trust company (1004) appears with a
  relationship back-dated to March, and a non-controlling stake is revised.

Deliberate quirks the pipeline must survive: a ``#ID_RSSD`` header, a byte-order
mark, a cp1252 byte, a row with one surplus field, two timestamp formats, an
impossible date, a relationship that ends before it starts, a phone column, and a
street address on a holding company (which silver must drop).
"""

from __future__ import annotations

import csv
import io
import zipfile
from datetime import date
from pathlib import Path

from .acquire import register

SAMPLE_DATES = (date(2026, 6, 30), date(2026, 8, 12))

ATTR_HEADER = ["ID_RSSD", "DT_START", "D_DT_START", "DT_END", "D_DT_END", "NM_LGL", "NM_SHORT", "ENTITY_TYPE",
               "CHTR_TYPE_CD", "PRIM_FED_REG", "BHC_IND", "FHC_IND", "BROAD_REG_CD", "EST_TYPE_CD", "ORG_TYPE_CD",
               "REASON_TERM_CD", "DT_EXIST_TERM", "D_DT_EXIST_TERM", "DT_OPEN", "D_DT_OPEN", "ID_RSSD_HD_OFF",
               "ID_FDIC_CERT", "ID_OCC", "ID_NCUA", "ID_LEI", "CITY", "STATE_ABBR_NM", "CNTRY_NM", "STREET_LINE1",
               "STREET_LINE2", "ZIP_CD", "PHONE_NUM"]
REL_HEADER = ["ID_RSSD_PARENT", "ID_RSSD_OFFSPRING", "D_DT_START", "D_DT_END", "RELN_LVL", "CTRL_IND", "PCT_EQUITY",
              "PCT_EQUITY_BRACKET", "EQUITY_IND", "REG_IND", "FC_IND"]
TRANS_HEADER = ["ID_RSSD_PREDECESSOR", "ID_RSSD_SUCCESSOR", "DT_TRANS", "TRNSFM_CD", "ACCT_METHOD"]

OPEN_INT, OPEN_TS = "99991231", "9999-12-31 00:00:00"


def _ts(d: str) -> str:
    return f"{d[:4]}-{d[4:6]}-{d[6:]} 00:00:00"


def _us(d: str) -> str:
    return f"{d[4:6]}/{d[6:]}/{d[:4]} 12:00:00 AM"


def _entity(rssd, start, name, short, etype, charter, reg, bhc="0", fhc="0", est="1", reason="0", term="0",
            head="0", cert="0", occ="0", lei="0", city="", state="", street="", zip_="", phone="", end=None):
    end_int = end or OPEN_INT
    return [str(rssd), start, _ts(start), end_int, OPEN_TS if end is None else _ts(end), name, short, etype,
            str(charter), reg, bhc, fhc, "1", est, "1", reason, term, _ts(term) if term != "0" else "",
            start, _ts(start), str(head), str(cert), str(occ), "0", lei, city, state, "UNITED STATES",
            street, "", zip_, phone]


def _rel(parent, child, start, end, lvl=1, ctrl=1, pct="100", eq="1"):
    return [str(parent), str(child), _us(start), _us(end or "99991231"), str(lvl), str(ctrl), pct, "", eq, "1", "0"]


def _rows(snapshot: date) -> dict[str, tuple[list[str], list[list[str]]]]:
    second = snapshot == SAMPLE_DATES[1]
    bank1_name = "FIRST EXAMPLE BANK, NATIONAL ASSOCIATION" if second else "FIRST EXAMPLE BANK"
    active = [
        _entity(1001, "18900101", bank1_name, "FIRST EXAMPLE BK", "NAT", 200, "OCC", cert=50001, occ=9001,
                lei="5493000EXAMPLE000001", city="SPRINGFIELD", state="IL", street="1 MAIN ST", zip_="62701",
                phone="2175550100"),
        _entity(2001, "19950601", "EXAMPLE BANCORP, INC.", "EXAMPLE BANCORP", "BHC", 500, "FRS", bhc="1", fhc="1",
                city="SPRINGFIELD", state="IL", street="100 MAIN ST", zip_="62701"),
        _entity(2002, "19970101", "EXAMPLE MIDCO, INC.", "EXAMPLE MIDCO", "BHC", 500, "FRS", bhc="1",
                city="SPRINGFIELD", state="IL"),
        _entity(2003, "19980301", "EXAMPLE FAMILY HOLDINGS, INC.", "EXAMPLE FAMILY HLDGS", "BHC", 500, "FRS", bhc="1",
                city="PEORIA", state="IL", street="12 ELM COURT", zip_="61602", phone="3095550199"),
    ]
    closed = [
        _entity(1003, "19200101", "FAILED EXAMPLE SAVINGS BANK", "FAILED EXAMPLE SVG", "SSB", 300, "FDIC",
                reason="5", term="20091030", cert=50003, city="DECATUR", state="IL", street="9 OAK ST", zip_="62523",
                end="20091030"),
    ]
    bank2 = ("SECOND EXAMPLE BANK", "SECOND EXAMPLE BK", "SMB", 200, "FRS")
    if second:
        closed.append(_entity(1002, "19500101", *bank2, reason="2", term="20260715", cert=50002, city="PEORIA",
                              state="IL", street="5 ELM ST", zip_="61602", end="20260715"))
        # cp1252 byte in the name (é): the file must still decode.
        active.append(_entity(1004, "20260301", "EXEMPLÉ TRUST COMPANY", "EXEMPLE TRUST", "NTC", 250, "FDIC",
                              city="CHICAGO", state="IL", street="77 LAKE ST", zip_="60601"))
    else:
        active.insert(1, _entity(1002, "19500101", *bank2, cert=50002, city="PEORIA", state="IL",
                                 street="5 ELM ST", zip_="61602"))
        active[0] = active[0] + ["SURPLUS"]  # one row with a field the header does not name
    branches = [
        _entity(3001, "20100415", "FIRST EXAMPLE BANK DOWNTOWN BRANCH", "DOWNTOWN", "DBR", 0, "OCC", est="2",
                head=1001, city="SPRINGFIELD", state="IL", street="200 WASHINGTON ST", zip_="62701"),
    ]
    rels = [
        _rel(2002, 1001, "20010101", None),
        _rel(2001, 2002, "20050301", None),
        _rel(2001, 1001, "20050301", None, lvl=2),  # indirect: excluded from the top-holder walk
        _rel(2003, 1002, "19980501", "20260715" if second else None, pct="80"),
        _rel(2003, 1003, "19900101", "20091030"),
        _rel(2001, 1003, "20000101", "20091030", ctrl=2, pct="12" if second else "10"),
    ]
    if second:
        rels.append(_rel(2001, 1004, "20260301", None))  # back-dated: absent from the June file
    else:
        rels.append(_rel(2002, 1002, "20100101", "20050101"))  # ends before it starts: rejected
    trans = [["1003", "1001", "20091030", "50", "2"]]
    if second:
        trans += [["1002", "1001", "20260715", "1", "2"], ["1005", "1001", "20261340", "1", "2"]]
    return {
        "CSV_ATTRIBUTES_ACTIVE": (["#ID_RSSD"] + ATTR_HEADER[1:] if second else ATTR_HEADER, active),
        "CSV_ATTRIBUTES_CLOSED": (ATTR_HEADER, closed),
        "CSV_ATTRIBUTES_BRANCHES": (ATTR_HEADER, branches),
        "CSV_RELATIONSHIPS": (REL_HEADER, rels),
        "CSV_TRANSFORMATIONS": (TRANS_HEADER, trans),
    }


def write_sample(raw_root: Path, snapshot: date) -> Path:
    """Write the five zips for one sample snapshot into ``raw_root/<date>/`` and register them."""
    snap_dir = Path(raw_root) / snapshot.isoformat()
    snap_dir.mkdir(parents=True, exist_ok=True)
    second = snapshot == SAMPLE_DATES[1]
    for stem, (header, rows) in _rows(snapshot).items():
        buf = io.StringIO(newline="")
        w = csv.writer(buf, lineterminator="\r\n")
        w.writerow(header)
        w.writerows(rows)
        text = buf.getvalue()
        if second and stem == "CSV_RELATIONSHIPS":
            data = text.encode("utf-8-sig")  # byte-order mark
        elif second and stem == "CSV_ATTRIBUTES_ACTIVE":
            data = text.encode("cp1252")
        else:
            data = text.encode("utf-8")
        with zipfile.ZipFile(snap_dir / f"{stem}.zip", "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"{stem}.csv", data)
    register(snap_dir, snapshot)
    return snap_dir


def write_samples(data_root: Path) -> list[Path]:
    return [write_sample(Path(data_root) / "raw", d) for d in SAMPLE_DATES]
