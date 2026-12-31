"""The release checks in checks/ print counts, never values."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import duckdb

CHECKS = Path(__file__).resolve().parents[1] / "checks"
SECRET_EMAIL = "jo.smith@example.com"
SECRET_STREET = "185 Berry Street"


def _write(path: Path, sql: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    duckdb.sql(f"copy ({sql}) to '{path}' (format parquet)")


def test_contact_scan_counts_contact_shapes_without_printing_them(tmp_path):
    _write(tmp_path / "gold" / "demo.parquet", f"""
        select * from (values
          ('write to {SECRET_EMAIL}', '(415) 555-0100', '{SECRET_STREET}', null),
          ('nothing here', '0012345678', 'Hill top', 'Jo'),
          ('PO Box 9', 'Tel: 4155550100', '12 N Main St', null)
        ) t(remark_text, frn, structure_street_address, last_name)""")
    _write(tmp_path / "silver" / "reg_en" / "2026-11-29" / "data.parquet",
           "select 'plain text' as remark_text")
    _write(tmp_path / "bronze" / "reg_en" / "2026-11-29" / "data.parquet",
           f"select '{SECRET_EMAIL}' as email")  # private layer: never scanned

    out = subprocess.run([sys.executable, str(CHECKS / "contact_scan.py"), "--data", str(tmp_path)],
                         check=True, capture_output=True, text=True)
    text = out.stdout + out.stderr
    assert SECRET_EMAIL not in text and SECRET_STREET not in text and "Jo\t" not in text
    rows = {tuple(line.split("\t")[:2]): line.split("\t")[2:] for line in out.stdout.splitlines()[1:]}
    # non_null, email, phone, street, po_box, note
    assert rows[("asr.gold.demo", "remark_text")] == ["3", "1", "0", "0", "1", "review"]
    assert rows[("asr.gold.demo", "frn")] == ["3", "0", "2", "0", "0", "review"]
    assert rows[("asr.gold.demo", "structure_street_address")][-1] == "site location (expected)"
    assert rows[("asr.gold.demo", "last_name")] == ["1", "0", "0", "0", "0", "SHOULD BE EMPTY"]
    assert not any(label.startswith("asr.bronze") for label, _ in rows)
    assert ("asr.silver.reg_en@2026-11-29", "remark_text") not in rows  # scanned, nothing found
    assert "scanned 2 files" in out.stderr


def test_contact_scan_strict_stops_on_the_runbook_rule_and_honours_the_allow_list(tmp_path):
    _write(tmp_path / "gold" / "demo.parquet", f"""
        select * from (values ('{SECRET_STREET}', 'Acme Tower Co', null),
                              ('plain', '{SECRET_STREET} LLC', null)
        ) t(remark_text, entity_name, last_name)""")
    scan = [sys.executable, str(CHECKS / "contact_scan.py"), "--data", str(tmp_path), "--strict"]

    out = subprocess.run(scan, capture_output=True, text=True)
    assert out.returncode == 1  # a street hit outside the name columns stops it
    assert "1 column(s) stop" in out.stderr and SECRET_STREET not in out.stdout + out.stderr

    allow = tmp_path / "allow.tsv"
    allow.write_text("# checked privately\nasr.gold.demo\tremark_text\n")
    out = subprocess.run([*scan, "--allow", str(allow)], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr  # entity_name's street-like business name never stops it
    assert "ok: 0 column(s) stop" in out.stderr

    _write(tmp_path / "gold" / "people.parquet", "select 'Jo' as last_name")
    out = subprocess.run([*scan, "--allow", str(allow)], capture_output=True, text=True)
    assert out.returncode == 1  # SHOULD BE EMPTY always stops

    out = subprocess.run(scan[:-1], capture_output=True, text=True)
    assert out.returncode == 0  # without --strict it only reports, as before
