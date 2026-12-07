"""Which Individual or missing-type names are published (DHK, 2026-12-06), and that no
withheld name or attention line leaks into any silver or gold file.

The synthetic snapshots get extra filers here, all invented:
ASR (2026-11-29 only)
* RANCHO SECRETO, type I, FRN ...555, 10 current registrations: published (holdings).
* NINEFOLD PRIVATEPERSON, type I, FRN ...777, 9 registrations: withheld.
* ARCHIVED ANNE, type I, FRN ...888, 10 registrations but one archived: withheld.
* SAMEFRN PARTNER, no type, FRN ...666, beside SAMEFRN HOLDINGS LLC (type L, same FRN): published.
* NAMEMATCH CO, type I, no FRN, beside "Namematch, Co." (type C, no FRN): published (name key).
* a person filed by name parts only (SECRETFIRST SECRETLAST), type I: withheld.
ULS (both snapshots)
* GLIMMER INDIVIDUAL, applicant I, FRN ...666, beside GLIMMER HOLDINGS INC (applicant C, same FRN): published.
* ORVILLE MANYLICENCES, applicant I, 12 licences: withheld (ULS has no holdings rule).
* NAMEKEY RADIO, no applicant type, no FRN, beside "Namekey Radio" (applicant C) in another family: published.
"""

import importlib.util
from pathlib import Path

import duckdb
import pyarrow.parquet as pq
import pytest

from fccasr import pipeline as asr_pipeline
from fccasr import sample as asr_sample
from fccasr import withhold
from fccasr.uls import pipeline as uls_pipeline
from fccasr.uls import sample as uls_sample

EXP = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("names_withheld", EXP / "checks" / "names_withheld.py")
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

WITHHELD_VALUES = ["NINEFOLD", "PRIVATEPERSON", "ARCHIVED ANNE", "SECRETFIRST", "SECRETLAST",
                   "ATTN NINEFOLD", "ATTN ANNE", "ATTN SECRETFIRST", "ORVILLE", "MANYLICENCES",
                   "PHONEY", "555-0123", "PO BOX 77", "SPARKY", "INFO@SPARKY"]
PUBLISHED = {"RANCHO SECRETO": "ATTN RANCHO DESK", "SAMEFRN PARTNER": "ATTN SAMEFRN DESK",
             "NAMEMATCH CO": None}


def _asr_extra(snapshot):
    if snapshot != asr_sample.SNAPSHOTS[-1]:
        return {"RA": [], "CO": [], "EN": []}
    out = {"RA": [], "CO": [], "EN": []}
    n = 0

    def reg(name, code, frn, att="", archived=False, **kw):
        nonlocal n
        n += 1
        r, usi = f"20{n:05d}", 3000 + n
        out["RA"].append(asr_sample._ra(r, usi, "C", archive_flag_code="A" if archived else "C"))
        out["CO"].append(asr_sample._co(r, usi, lat=(36, n % 60, 0.0)))
        out["EN"].append(asr_sample._en(r, usi, name, code=code, frn=frn, attention=att, **kw))

    for _ in range(withhold.PUBLISH_MIN_STRUCTURES):
        reg("RANCHO SECRETO", "I", "0000000555", "ATTN RANCHO DESK")
    for _ in range(withhold.PUBLISH_MIN_STRUCTURES - 1):
        reg("NINEFOLD PRIVATEPERSON", "I", "0000000777", "ATTN NINEFOLD")
    for k in range(withhold.PUBLISH_MIN_STRUCTURES):
        reg("ARCHIVED ANNE", "I", "0000000888", "ATTN ANNE", archived=k == 0)
    reg("SAMEFRN PARTNER", "", "0000000666", "ATTN SAMEFRN DESK")
    reg("SAMEFRN HOLDINGS LLC", "L", "0000000666")
    reg("NAMEMATCH CO", "I", "")
    reg("Namematch, Co.", "C", "")
    reg("", "I", "0000000999", "ATTN SECRETFIRST", first_name="SECRETFIRST", last_name="SECRETLAST")
    reg("PHONEY TOWERS LLC 415-555-0123", "L", "0000000444")  # a business, but contact text (#64)
    reg("ATTNBOX CORP", "C", "0000000333", "ATTN PO BOX 77")  # name published, attention withheld
    return out


def _uls_extra():
    h, e = uls_sample.hd, uls_sample.en
    micro_hd = [h(6001, "WQZZ001", "MG"), h(6002, "WQZZ002", "MG")]
    micro_en = [e(6001, "WQZZ001", "L", "GLIMMER INDIVIDUAL", applicant="I", frn="0000000666",
                  attention_line="ATTN GLIMMER DESK"),
                e(6002, "WQZZ002", "L", "GLIMMER HOLDINGS INC", applicant="C", frn="0000000666",
                  attention_line="ATTN OPS DESK"),
                e(6015, "WQZZ015", "L", "NAMEKEY RADIO", applicant="", frn=""),
                e(6020, "WQZZ020", "L", "SPARKY RADIO info@sparky.example", applicant="C", frn="0000000222")]
    micro_hd += [h(6015, "WQZZ015", "MG"), h(6020, "WQZZ020", "MG")]
    for k in range(12):
        usi, call = 6100 + k, f"WQYY{k:03d}"
        micro_hd.append(h(usi, call, "MG"))
        micro_en.append(e(usi, call, "L", "ORVILLE MANYLICENCES", applicant="I", frn="0000000777",
                          attention_line="ORVILLE MANYLICENCES"))
    lm_hd = [h(6016, "WQZZ016", "IG")]
    lm_en = [e(6016, "WQZZ016", "L", "Namekey Radio", applicant="C", frn="")]
    return {"micro": {"HD": micro_hd, "EN": micro_en}, "lmpriv": {"HD": lm_hd, "EN": lm_en}}


@pytest.fixture(scope="module")
def root(tmp_path_factory) -> Path:
    mp = pytest.MonkeyPatch()
    base_regs, base_fams = asr_sample.registrations, uls_sample.families

    def regs(snapshot):
        out = base_regs(snapshot)
        for rt, rows in _asr_extra(snapshot).items():
            out[rt] = out[rt] + rows
        return out

    def fams(snapshot):
        out = base_fams(snapshot)
        for fam, members in _uls_extra().items():
            for rt, rows in members.items():
                out[fam][rt] = out[fam][rt] + rows
        return out

    mp.setattr(asr_sample, "registrations", regs)
    mp.setattr(uls_sample, "families", fams)
    try:
        r = tmp_path_factory.mktemp("names") / "data"
        asr_sample.write_sample(r / "raw")
        asr_pipeline.rebuild(r)
        uls_sample.write_sample(uls_pipeline.paths(r)["raw"])
        uls_pipeline.rebuild(r)
    finally:
        mp.undo()
    return r


def q(sql: str):
    return duckdb.connect().sql(sql).fetchall()


def test_asr_published_and_withheld_owners(root):
    rows = q(f"""select coalesce(entity_name, '(withheld)'), name_withheld, count(*)
                 from '{root}/gold/dim_owner.parquet' where is_current and registration_number like '20%'
                 group by all order by 1""")
    got = {name: (w, n) for name, w, n in rows}
    assert got["RANCHO SECRETO"] == (False, withhold.PUBLISH_MIN_STRUCTURES)
    assert got["SAMEFRN PARTNER"] == (False, 1) and got["SAMEFRN HOLDINGS LLC"] == (False, 1)
    assert got["NAMEMATCH CO"] == (False, 1)
    # nine (NINEFOLD) + ten (ARCHIVED ANNE: nine current, one archived) + one name-parts person
    assert got["(withheld)"][0] is True
    assert not any(v in name for name in got for v in WITHHELD_VALUES)


def test_asr_attention_follows_the_name(root):
    rows = q(f"""select entity_name, attention, name_withheld
                 from '{root}/silver/reg_en/2026-11-29/data.parquet' where registration_number like '20%'""")
    for name, att, withheld in rows:
        if withheld:
            assert name is None and att is None
        elif name in PUBLISHED:
            assert att == PUBLISHED[name]
    assert ("RANCHO SECRETO", "ATTN RANCHO DESK", False) in rows


def test_original_sample_owners_stay_withheld(root):
    rows = dict(q(f"""select registration_number, name_withheld from '{root}/gold/dim_owner.parquet'
                      where is_current and registration_number in ('1000001', '1000002', '1000004')"""))
    assert rows == {"1000001": False, "1000002": True, "1000004": True}


def test_uls_published_and_withheld_licensees(root):
    rows = q(f"""select unique_system_identifier, licensee_name, licensee_name_withheld
                 from '{root}/uls/gold/uls_dim_licence.parquet' where is_current and unique_system_identifier >= 6000""")
    got = {usi: (name, w) for usi, name, w in rows}
    assert got[6001] == ("GLIMMER INDIVIDUAL", False)
    assert got[6002] == ("GLIMMER HOLDINGS INC", False)
    assert got[6015] == ("NAMEKEY RADIO", False)
    assert all(got[6100 + k] == (None, True) for k in range(12))  # no holdings rule for ULS
    att = dict(q(f"""select unique_system_identifier, attention_line from '{root}/uls/silver/uls_en/2026-11-29/data.parquet'
                     where unique_system_identifier >= 6000"""))
    assert att[6001] == "ATTN GLIMMER DESK" and att[6002] == "ATTN OPS DESK"
    assert all(att[6100 + k] is None for k in range(12))


def test_no_withheld_name_or_attention_in_any_published_file(root):
    files = [f for layer in ("silver", "gold", "uls/silver", "uls/gold") for f in (root / layer).rglob("*.parquet")]
    assert len(files) > 20
    for path in files:
        t = pq.read_table(path)
        for col in t.columns:
            if str(col.type) != "string":
                continue
            for v in set(col.to_pylist()) - {None}:
                assert not any(w in v.upper() for w in WITHHELD_VALUES), (path.name, v)


def test_names_withheld_check_passes_and_prints_counts_only(root, capsys):
    assert check.main(["--data", str(root)]) == 0
    out = capsys.readouterr().out
    assert "skipped" not in out
    for v in WITHHELD_VALUES + list(PUBLISHED) + ["0000000555", "0000000777"]:
        assert v.upper() not in out.upper(), v
    for line in out.splitlines():
        if line.startswith("  "):
            assert line.rsplit(": ", 1)[1].isdigit(), line


def test_names_withheld_check_fails_on_a_leak_without_printing_it(root, tmp_path, capsys):
    leak = tmp_path / "data"
    (leak / "gold").mkdir(parents=True)
    duckdb.connect().sql(f"""copy (select * replace (case when name_withheld then 'NINEFOLD LEAKED' else entity_name end
                                                    as entity_name)
                                   from '{root}/gold/dim_owner.parquet') to '{leak}/gold/dim_owner.parquet'""")
    assert check.main(["--data", str(leak)]) == 1
    out = capsys.readouterr().out
    assert "NINEFOLD" not in out and "result: FAIL" in out


def test_emit_refuses_text():
    for bad in ("NINEFOLD", None, True):
        with pytest.raises(TypeError):
            check.emit("label", bad)


def test_dataset_text_states_the_threshold():
    text = (Path(__file__).resolve().parents[1] / "bigquery" / "dataset.yml").read_text()
    assert f"{withhold.PUBLISH_MIN_STRUCTURES} or more current registrations" in " ".join(text.split())


def test_contact_text_withholds_a_business_name_and_an_attention_line(root):
    con = duckdb.connect()
    assert con.sql(f"""select entity_name, name_withheld from '{root}/gold/dim_owner.parquet'
                       where frn = '0000000444' and is_current""").fetchall() == [(None, True)]
    en = max(root.glob("silver/reg_en/*/data.parquet"))
    assert con.sql(f"""select attention, name_withheld from '{en}'
                       where entity_name = 'ATTNBOX CORP'""").fetchall() == [(None, False)]
    assert con.sql(f"""select licensee_name, licensee_name_withheld from '{root}/uls/gold/uls_dim_licence.parquet'
                       where unique_system_identifier = 6020""").fetchall() == [(None, True)]
