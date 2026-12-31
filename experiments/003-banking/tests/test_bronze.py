from bankdata.schema import normalise_header


def test_header_normalisation():
    assert normalise_header("﻿#id_rssd ") == "ID_RSSD"
    assert normalise_header('"Nm Lgl"') == "NM_LGL"


def test_file_quirks_are_survived_and_counted(reports):
    june, aug = reports[0]["bronze"]["files"], reports[1]["bronze"]["files"]
    assert june["active"]["rows_with_extra_fields"] == 1
    assert aug["active"]["encoding"] == "cp1252"
    assert aug["active"]["columns"][0] == "ID_RSSD"  # from "#ID_RSSD"
    assert aug["relationships"]["encoding"] == "utf-8-sig"


def test_bronze_keeps_everything_as_text_with_lineage(q):
    rows = q("select ID_RSSD, PHONE_NUM, source_line, nic_file, _extra_fields, length(source_sha256) "
             "from '{root}/bronze/attributes/2026-06-30.parquet' where ID_RSSD = '1001'")
    assert rows == [("1001", "2175550100", 2, "active", "SURPLUS", 64)]
    assert q("select count(*) from '{root}/bronze/attributes/2026-08-12.parquet'")[0][0] == 8
