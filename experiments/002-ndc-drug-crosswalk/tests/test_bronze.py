import json

from ndcx.bronze import read_text_table
from ndcx.sources import BY_TABLE, normalise


def test_normalise():
    assert normalise("NADAC_Per_Unit") == "nadac_per_unit"
    assert normalise("As of Date") == "as_of_date"
    assert normalise("﻿Item Code") == "item_code"
    assert normalise("2026 CODE") == "2026_code"


def test_header_found_below_title_lines_and_aliases_applied():
    text = ("ASP NDC-HCPCS Crosswalk\r\n\r\n"
            "2026 CODE,Short Description,NDC2,BILLUNITS,Surprise\r\n"
            "J9990,Fictimab,54321-0012-01,10,x\r\n")
    t, stats = read_text_table(text, BY_TABLE["cms_asp_ndc_hcpcs"])
    row = t.to_pylist()[0]
    assert stats["preamble_lines"] == 2
    assert (row["hcpcs_code"], row["ndc"], row["billunits"]) == ("J9990", "54321-0012-01", "10")
    assert json.loads(row["_extra_fields"]) == {"Surprise": "x"}
    assert row["_line_number"] == 4 and row["_source_field_count"] == 5
    assert "pkg_size" in stats["missing_columns"]["test"]


def test_rrf_trailing_pipe_and_positional_extras():
    text = "1|ENG||||||A1||||RXNORM|SCD|1|Name||N|4096|\n2|ENG||||||A2||||RXNORM|SCD|2|Two||N|4096|extra|\n"
    t, stats = read_text_table(text, BY_TABLE["rxnorm_rxnconso"])
    rows = t.to_pylist()
    assert [r["str"] for r in rows] == ["Name", "Two"]
    assert rows[0]["_source_field_count"] == 18 and rows[0]["_extra_fields"] is None
    assert json.loads(rows[1]["_extra_fields"]) == {"_pos_19": "extra"}
    assert stats["long_rows"] == 1


def test_values_are_kept_as_delivered_text():
    text = "NDC,NADAC_Per_Unit,Effective_Date\r\n00999010130, 0.1200 ,11/19/2026\r\n"
    t, _ = read_text_table(text, BY_TABLE["cms_nadac"])
    row = t.to_pylist()[0]
    assert row["nadac_per_unit"] == " 0.1200 " and row["effective_date"] == "11/19/2026"


def test_built_bronze_keeps_unexpected_columns_and_lineage(q):
    rows = q("select _extra_fields, _source_member, _source_sha256 is not null from "
             "'$root/bronze/fda_ndc_package/2026-11-22/data.parquet' where _extra_fields is not null")
    assert rows == [('{"FUTURE_FIELD": "future value"}', "ndctext.zip:package.txt", True)]


def test_bronze_keeps_cpt_rows_which_silver_withholds(q):
    assert q("select count(*) from '$root/bronze/cms_asp_payment_limit/2026-11-22/data.parquet' "
             "where hcpcs_code = '90999'") == [(1,)]
    assert q("select count(*) from '$root/silver/asp_payment_limit/*/data.parquet' "
             "where hcpcs_code = '90999'") == [(0,)]


def test_absent_sources_write_no_partition(built):
    assert not (built / "bronze" / "cms_asp_payment_limit" / "2026-11-29").exists()
    assert (built / "bronze" / "fda_ndc_product" / "2026-11-29" / "data.parquet").exists()


def test_nsde_monograph_id_header_maps_to_application_number():
    from ndcx.sources import SOURCES
    nsde = next(s for s in SOURCES if s.table == "fda_nsde")
    text = ('"Item Code",NDC11,"Proprietary Name","Dosage Form","Marketing Category",'
            '"Application Number or Monograph ID","Product Type","Marketing Start Date","Marketing End Date",'
            '"Billing Unit","Inactivation Date","Reactivation Date"\n'
            '0003-4215-91,00003421591,ONGLYZA,"TABLET, FILM COATED",NDA,NDA022350,"HUMAN PRESCRIPTION DRUG",'
            '20090731,20170430,,,\n')
    table, stats = read_text_table(text, nsde)
    assert stats["missing_columns"]["test"] == []
    assert stats["unexpected_columns"]["test"] == []
    assert table.column("application_number_or_citation").to_pylist() == ["NDA022350"]
