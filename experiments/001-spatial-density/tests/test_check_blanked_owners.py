"""checks/blanked_owner_holdings.py: right counts, and no name, FRN or attention value printed."""

import importlib.util
import re
from pathlib import Path

import duckdb
import pytest

from fccasr import pipeline as asr_pipeline
from fccasr import sample as asr_sample
from fccasr.uls import pipeline as uls_pipeline
from fccasr.uls import sample as uls_sample

EXP = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("blanked_owner_holdings", EXP / "checks" / "blanked_owner_holdings.py")
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

# Every string here is a value that must never reach the output.
SECRETS = ["SECRETRANCH", "ZEBULON", "QUILLFEATHER", "XAVIERA", "MOONBEAMSKY", "PUBLICCORP", "OPS DESK",
           "GLIMMERSTONE", "ORVILLE", "CONTACTPERSONA", "7777777771", "7777777772", "7777777779",
           "1 SECRET LANE", "HIDDENVILLE", "R000001", "R000031"]
LINE = re.compile(r"^( ?\S.*|  .+: -?\d+(\.\d)?%?)$")


def _write(con, path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = list(rows[0])
    values = ", ".join("(" + ", ".join("NULL" if r[c] is None else
                                      (str(r[c]) if isinstance(r[c], int) else "'" + r[c].replace("'", "''") + "'")
                                      for c in cols) + ")" for r in rows)
    con.sql(f"copy (select * from (values {values}) t({', '.join(cols)})) to '{path}' (format parquet)")


def _asr_en(i, reg, usi, code, name, frn, att, first=None, last=None, etype="O"):
    return {"registration_number": reg, "unique_system_identifier": usi, "entity_type": etype,
            "entity_type_code": code, "entity_name": name, "first_name": first, "mi": None, "last_name": last,
            "suffix": None, "frn": frn, "attention": att, "city": "HIDDENVILLE",
            "street_address": "1 SECRET LANE", "_line_number": i}


@pytest.fixture(scope="module")
def data(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("check") / "data"
    con = duckdb.connect()
    ra, en, i = [], [], 0
    owners = [("I", "SECRETRANCH ZEBULON", "7777777771", "ATTN: Zebulon Secretranch", 2, None, None),
              (None, "QUILLFEATHER TOWERS", "7777777772", "Quillfeather Towers", 30, None, None),
              ("I", None, None, "", 1, "XAVIERA", "MOONBEAMSKY"),
              ("C", "PUBLICCORP INC", "7777777779", "ATTN OPS DESK", 5, None, None)]
    for code, name, frn, att, n, first, last in owners:
        for _ in range(n):
            i += 1
            reg, usi = f"R{i:06d}", 1000 + i
            ra.append({"registration_number": reg, "unique_system_identifier": usi, "_line_number": i})
            en.append(_asr_en(i, reg, usi, code, name, frn, att, first, last))
            en.append(_asr_en(10_000 + i, reg, usi, "I", "CONTACTPERSONA", None, "CONTACTPERSONA", etype="R"))
    _write(con, root / "bronze/reg_ra/2026-11-29/data.parquet", ra)
    _write(con, root / "bronze/reg_en/2026-11-29/data.parquet", en)
    # An older snapshot that must be ignored.
    _write(con, root / "bronze/reg_ra/2026-11-01/data.parquet", ra[:1])
    _write(con, root / "bronze/reg_en/2026-11-01/data.parquet", en[:1])

    def uls(i, usi, etype, code, name, frn, att):
        return {"unique_system_identifier": usi, "entity_type": etype, "applicant_type_code": code,
                "entity_name": name, "first_name": None, "mi": None, "last_name": None, "suffix": None,
                "frn": frn, "attention_line": att, "_line_number": i}
    lm = [uls(1, 1, "L", "I", "ORVILLE GLIMMERSTONE", "7777777771", "C/O Glimmerstone Holdings"),
          uls(2, 2, "L", "I", "ORVILLE GLIMMERSTONE", "7777777771", "C/O Glimmerstone Holdings"),
          uls(3, 2, "CL", "I", "CONTACTPERSONA", None, "CONTACTPERSONA")]
    mw = [uls(1, 3, "L", "I", "ORVILLE GLIMMERSTONE", "7777777771", None),
          uls(2, 4, "L", "C", "PUBLICCORP INC", "7777777779", "OPS DESK")]
    _write(con, root / "uls/bronze/uls_en/2026-11-29/LM.parquet", lm)
    _write(con, root / "uls/bronze/uls_en/2026-11-29/MW.parquet", mw)
    return root


def _run(capsys, root: Path) -> tuple[int, str]:
    code = check.main(["blanked_owner_holdings.py", str(root)])
    return code, capsys.readouterr().out


def _section(out: str, title: str) -> dict[str, str]:
    block = out.split(title, 1)[1].split("\nULS licences", 1)[0] if title.startswith("ASR") else out.split(title, 1)[1]
    return dict(line.strip().rsplit(": ", 1) for line in block.splitlines() if line.startswith("  "))


def test_no_value_prints(capsys, data):
    code, out = _run(capsys, data)
    assert code == 0
    upper = out.upper()
    for s in SECRETS:
        assert s.upper() not in upper, s
    for line in out.splitlines():
        assert line == "" or LINE.match(line), line
    # Only numbers follow a label; headers carry no data beyond the snapshot date.
    for line in out.splitlines():
        if line.startswith("  "):
            assert re.fullmatch(r"-?\d+(\.\d)?%?", line.rsplit(": ", 1)[1]), line


def test_emit_refuses_text():
    for bad in ("SECRETRANCH", None, True, b"x"):
        with pytest.raises(TypeError):
            check.emit("label", bad)


def test_asr_counts(capsys, data):
    _, out = _run(capsys, data)
    s = _section(out, "ASR structures")
    assert "2026-11-29" in out and "2026-11-01" not in out
    assert s["structures in snapshot"] == "38"
    assert s["structures with owner name blanked"] == "33"
    assert s["owners"] == "3"
    assert s["structures held"] == "33"
    assert s["owners with no FRN (keyed by normalized name)"] == "1"
    assert s["1: owners"] == "1" and s["2: owners"] == "1" and s["11 to 50: owners"] == "1"
    assert s["51+: owners"] == "0"
    assert s["owners in the cut"] == "1" and s["smallest holding inside the cut"] == "30"
    assert s["N=2: owners"] == "2" and s["N=2: blanked structures unblanked"] == "32"
    assert s["N=5: owners"] == "1" and s["N=25: blanked structures unblanked"] == "30"
    assert s["blanked structures with attention present"] == "32"
    assert s["of those, attention equals the blanked name"] == "30"
    assert s["of those, attention contains every word of the blanked name"] == "32"
    assert s["of those, attention shares a word (3+ letters) with the blanked name"] == "32"
    assert s["published-name structures with attention present"] == "5"
    assert s["N=10: unblanked structures with attention present"] == "30"


def test_uls_counts(capsys, data):
    _, out = _run(capsys, data)
    s = _section(out, "ULS licences")
    assert s["licences in snapshot"] == "4"
    assert s["licences with owner name blanked"] == "3"
    assert s["owners"] == "1" and s["licences held"] == "3"
    assert s["3 to 5: owners"] == "1"
    assert s["blanked licences with attention present"] == "2"
    assert s["of those, attention equals the blanked name"] == "0"
    assert s["of those, attention shares a word (3+ letters) with the blanked name"] == "2"
    assert s["owners whose FRN or name also holds published (typed) rows"] == "0"


def test_missing_data_folder(capsys, tmp_path):
    code, out = _run(capsys, tmp_path)
    assert code == 1 and "skipped" in out


@pytest.fixture(scope="module")
def built_both(tmp_path_factory) -> Path:
    r = tmp_path_factory.mktemp("check_real") / "data"
    asr_sample.write_sample(r / "raw")
    asr_pipeline.rebuild(r)
    uls_sample.write_sample(uls_pipeline.paths(r)["raw"])
    uls_pipeline.rebuild(r)
    return r


def test_runs_on_pipeline_bronze(capsys, built_both):
    """The real bronze layout from the synthetic pipeline, ASR and ULS."""
    code, out = _run(capsys, built_both)
    assert code == 0
    assert "ASR structures (newest" in out and "ULS licences (newest" in out
    for line in out.splitlines():
        assert line == "" or LINE.match(line), line
