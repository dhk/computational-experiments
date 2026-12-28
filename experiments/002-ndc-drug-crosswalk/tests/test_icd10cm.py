"""Condition to ICD-10-CM: OBO and NCHS parsers, silver ontology and code tables, the mapping, gold and the guard."""

import json

import pytest

from ndcx import icd10cm, ontology, pipeline, sample, weekly

S1, S2 = "2026-11-22", "2026-11-29"


# -- parsers -----------------------------------------------------------------------------------------

def test_obo_tags_split_qualifiers_and_comments_but_not_inside_quoted_or_plain_text():
    lines = ["format-version: 1.2", "data-version: releases/2026-11-30/doid.obo", "",
             "[Term]", "id: DOID:1", "name: odd {name} ! not a comment",
             'def: "Pain ! with {braces}." [url:x] {source="a"}',
             'xref: ICD10CM:E11.9 {source="MONDO:equivalentTo", source="DOID:2"} ! diabetes',
             "is_a: DOID:3 ! parent", "", "[Typedef]", "id: part_of", "xref: NOT:me"]
    rows = [r for _, r in ontology.obo_tags(lines)]
    assert {r["ontology_version"] for r in rows} == {"releases/2026-11-30/doid.obo"}
    assert all(r["term_id"] == "DOID:1" for r in rows) and len(rows) == 5  # nothing from the [Typedef]
    by_tag = {r["tag"]: r for r in rows}
    assert by_tag["name"]["value"] == "odd {name} ! not a comment" and by_tag["name"]["qualifiers"] is None
    assert by_tag["def"]["value"] == '"Pain ! with {braces}." [url:x]' and by_tag["def"]["qualifiers"] == 'source="a"'
    assert by_tag["xref"]["value"] == "ICD10CM:E11.9"
    assert by_tag["xref"]["qualifiers"] == 'source="MONDO:equivalentTo", source="DOID:2"'
    assert by_tag["xref"]["comment"] == "diabetes"
    assert (by_tag["is_a"]["value"], by_tag["is_a"]["comment"]) == ("DOID:3", "parent")


def test_order_file_is_read_by_fixed_width():
    line = f"{'00012':>5} {'E1165':<7} 1 {'Type 2 diabetes mellitus with hyperglycemia':<60} " \
           "Type 2 diabetes mellitus with hyperglycemia"
    [(n, row)] = list(ontology.icd10cm_order([line, "   "]))
    assert n == 1
    assert (row["order_number"], row["code"], row["header_flag"]) == ("00012", "E1165", "1")
    assert row["short_description"] == row["long_description"] == "Type 2 diabetes mellitus with hyperglycemia"


def test_tabular_chapter_gives_one_row_per_category_with_its_section():
    import xml.etree.ElementTree as ET
    chapter = ET.fromstring(
        "<chapter><name>4</name><desc>Endocrine, nutritional and metabolic diseases (E00-E89)</desc>"
        "<section id='E08-E13'><desc>Diabetes mellitus (E08-E13)</desc>"
        "<diag><name>E11</name><desc>Type 2 diabetes mellitus</desc><diag><name>E11.9</name></diag></diag>"
        "</section></chapter>")
    rows = list(icd10cm.chapter_categories(chapter))
    assert [(r["chapter_number"], r["section_id"], r["category_code"], r["category_title"]) for r in rows] == [
        ("4", "E08-E13", "E11", "Type 2 diabetes mellitus")]



def test_zip_member_patterns_take_cdcs_own_file_names():
    import re
    from ndcx.sources import BY_TABLE
    order, tabular = BY_TABLE["icd10cm_order"].member, BY_TABLE["icd10cm_tabular"].member
    for name in ("icd10cm-code-descriptions-2027/icd10cm-order-2027.txt", "Code Descriptions/icd10cm_order_2026.txt"):
        assert re.fullmatch(order, name)
    for name in ("icd10cm-table-and-index-2027/icd10cm-tabular_-2027.xml", "Table and Index/icd10cm_tabular_2026.xml"):
        assert re.fullmatch(tabular, name)
    assert not re.fullmatch(tabular, "icd10cm-table-and-index-2027/icd10cm-index-2027.xml")

# -- silver ------------------------------------------------------------------------------------------

def test_disease_xref_normalises_codes_and_reads_mondo_equivalence(q):
    rows = q(f"select source, term_id, xref_system, xref_code, is_equivalent "
             f"from '$root/silver/disease_xref/{S1}/data.parquet' where source = 'mondo' order by all")
    eq = {(r[1], r[3]): r[4] for r in rows}
    assert eq[("MONDO:0000001", "I10")] is True
    assert eq[("MONDO:0000002", "E08-E13")] is False  # relatedTo
    assert eq[("MONDO:0000005", "G89")] is False  # broadMatch
    assert eq[("MONDO:0000004", "D900003")] is False  # obsoleteEquivalent is not an equivalence
    assert q(f"select distinct is_equivalent from '$root/silver/disease_xref/{S1}/data.parquet' "
             "where source = 'doid'") == [(None,)]


def test_icd10cm_code_has_levels_parents_and_billable_flags(q):
    rows = {r[0]: r[1:] for r in q(
        f"select icd10cm_code, level, is_billable, parent_code, chapter_code, block_code "
        f"from '$root/silver/icd10cm_code/{S2}/data.parquet'")}
    assert rows["E00-E89"] == ("chapter", False, None, "E00-E89", None)
    assert rows["E08-E13"] == ("block", False, "E00-E89", "E00-E89", "E08-E13")
    assert rows["E11"] == ("category", False, "E08-E13", "E00-E89", "E08-E13")
    assert rows["E11.65"] == ("code", True, "E11.6", "E00-E89", "E08-E13")
    assert rows["I10"] == ("category", True, "I10-I1A", "I00-I99", "I10-I1A")
    assert "E11.A" in rows and "E11.A" not in {r[0] for r in q(
        f"select icd10cm_code from '$root/silver/icd10cm_code/{S1}/data.parquet'")}


def test_bad_codes_flags_and_unknown_codes_are_rejected(q):
    rejects = set(q(f"select source_table, value, reason from '$root/silver/rejects/{S1}/data.parquet'"))
    assert ("icd10cm_order", "E1!", "icd10cm_code_malformed") in rejects
    assert ("icd10cm_order", "X", "icd10cm_flag_malformed") in rejects
    assert ("doid_term", "ICD10CM:E11.9.9", "ontology_xref_malformed") in rejects
    assert ("doid_term", "Z99.99", "icd10cm_code_unknown") in rejects


def test_mapping_rows_match_types_and_agreement(q):
    rows = q(f"select mesh_id, source, icd10cm_code, match_type, path_length, via_term_id, agreement "
             f"from '$root/silver/condition_icd10cm/{S1}/data.parquet' order by all")
    assert rows == [
        ("M0900001", "doid", "I10", "exact", 0, "DOID:9001", "agree"),
        ("M0900001", "mondo", "I10", "exact", 0, "MONDO:0000001", "agree"),
        ("M0900002", "doid", "R52", "ancestor", 1, "DOID:9003", None),  # pain borrows its parent's code
        ("M0900002", "mondo", "G89", "broader", 0, "MONDO:0000005", "single_source"),
        ("M0900002", "mondo", "G89.29", "exact", 0, "MONDO:0000005", "single_source"),
        ("M0900003", "doid", "I63.9", "exact", 0, "DOID:9004", "single_source"),  # Mondo's MeSH link is obsolete
        ("M0900004", "doid", "E11", "exact", 0, "DOID:9005", "nested"),
        ("M0900004", "mondo", "E08-E13", "range", 0, "MONDO:0000002", "nested"),
        ("M0900004", "mondo", "E11.9", "exact", 0, "MONDO:0000002", "nested"),
    ]


def test_mapping_follows_new_ontology_releases_and_drops_obsolete_terms(q):
    rows = q(f"select mesh_id, source, source_term_id, icd10cm_code, match_type, agreement, source_version "
             f"from '$root/silver/condition_icd10cm/{S2}/data.parquet' where mesh_id in ('M0900002', 'M0900006') "
             "order by all")
    assert ("M0900002", "doid", "DOID:9002", "G89.29", "exact", "agree", "2026-11-29") in rows
    assert ("M0900006", "mondo", "MONDO:0000003", "E88.9", "exact", "single_source", "2026-11-15") in rows
    assert not [r for r in rows if r[2] == "DOID:9006"]  # obsolete
    assert not [r for r in rows if r[4] == "ancestor"]  # DOID now gives pain its own code


def test_build_report_counts_coverage(built):
    cov = json.loads((built / "reports" / f"{S1}.json").read_text())["silver"]["icd10cm_map"]
    assert (cov["conditions"], cov["conditions_with_own_codes"], cov["conditions_coded_by_both"]) == (4, 4, 2)
    assert (cov["both_agree"], cov["both_nested"], cov["both_disagree"]) == (1, 1, 0)
    assert cov["sources"]["doid"]["conditions_ancestor_only"] == 1
    assert cov["sources"]["doid"]["codes_not_in_icd10cm"] == 1
    assert cov["terms_with_icd10cm"] == {"doid": 5, "mondo": 5}


def test_icd10cm_xrefs_marked_obsolete_are_never_mapped(q):
    assert q(f"select xref_qualifier from '$root/silver/disease_xref/{S1}/data.parquet' "
             "where term_id = 'MONDO:0000001' and xref_code = 'I63.9'") == [('source="MONDO:obsoleteEquivalent"',)]
    for snap in (S1, S2):
        assert q(f"select count(*) from '$root/silver/condition_icd10cm/{snap}/data.parquet' "
                 "where source = 'mondo' and source_term_id = 'MONDO:0000001' and icd10cm_code = 'I63.9'") == [(0,)]


def test_coverage_keeps_ontology_figures_when_a_snapshot_does_not_refresh_an_ontology(tmp_path):
    from datetime import date
    root = tmp_path / "data"
    sample.write_sample(root / "raw")
    (root / "raw" / S2 / "doid.obo").unlink()  # neither ontology arrives with the second snapshot
    pipeline.build_snapshot(root, date.fromisoformat(S1))
    report = pipeline.build_snapshot(root, date.fromisoformat(S2))["silver"]
    assert "ontology" not in report or not report["ontology"]
    assert report["icd10cm_map"]["terms_with_icd10cm"] == {"doid": 5, "mondo": 5}


# -- gold --------------------------------------------------------------------------------------------

def test_gold_bridge_keys_resolve_to_dimensions(q):
    assert q("select count(*) from '$root/gold/bridge_condition_icd10cm.parquet' b "
             "where not exists (select 1 from '$root/gold/dim_icd10cm.parquet' d where d.icd10cm_code = b.icd10cm_code)"
             ) == [(0,)]
    assert q("select count(*) from '$root/gold/bridge_condition_icd10cm.parquet' b where b.is_current and "
             "not exists (select 1 from '$root/gold/dim_condition.parquet' d where d.mesh_id = b.condition_id)"
             ) == [(0,)]


def test_gold_bridge_keeps_history_and_dim_keeps_fiscal_years(q):
    assert ("M0900002", "doid", "R52", "ancestor", False) in q(
        "select condition_id, source, icd10cm_code, match_type, is_current "
        "from '$root/gold/bridge_condition_icd10cm.parquet'")
    assert q("select icd10cm_code, first_fiscal_year, last_fiscal_year, in_newest_release "
             "from '$root/gold/dim_icd10cm.parquet' where icd10cm_code in ('E11.A', 'E11.9') order by 1") == [
        ("E11.9", 2026, 2027, True), ("E11.A", 2027, 2027, True)]


# -- guard -------------------------------------------------------------------------------------------

def _cov(own=100, doid=600, mondo=900, rows=500):
    return {"rows": rows, "conditions_with_own_codes": own, "terms_with_icd10cm": {"doid": doid, "mondo": mondo}}


def test_guard_stops_on_a_large_drop_or_no_rows_only():
    assert pipeline.coverage_problems(_cov(), _cov(own=91)) == []
    [problem] = pipeline.coverage_problems(_cov(), _cov(own=89))
    assert problem.startswith("conditions with their own ICD-10-CM codes: 100 -> 89")
    assert pipeline.coverage_problems(_cov(), _cov(mondo=0))[0].startswith("mondo terms with an ICD-10-CM xref")
    assert pipeline.coverage_problems(None, _cov(rows=0)) == ["the mapping was built but has no rows"]
    assert pipeline.coverage_problems(_cov(), {"skipped": "no silver icd10cm_code yet"}) == []
    assert pipeline.coverage_problems(None, _cov()) == []


def _reports_with(root, snap, cov):
    (root / "reports").mkdir(parents=True, exist_ok=True)
    (root / "reports" / f"{snap}.json").write_text(json.dumps({"silver": {"icd10cm_map": cov}}))


def test_guard_compares_with_the_newest_earlier_build(tmp_path):
    from datetime import date
    _reports_with(tmp_path, "2026-11-01", _cov(own=10))
    _reports_with(tmp_path, "2026-11-08", _cov(own=20))
    _reports_with(tmp_path, "2026-11-15", {"skipped": "x"})
    prev = pipeline.previous_coverage(tmp_path, date(2026, 11, 22))
    assert prev["snapshot_date"] == "2026-11-08" and prev["conditions_with_own_codes"] == 20


def test_build_refuses_gold_on_a_coverage_drop_unless_a_reason_is_given(tmp_path, monkeypatch):
    from datetime import date
    root = tmp_path / "data"
    sample.write_sample(root / "raw")
    pipeline.build_snapshot(root, date.fromisoformat(S1))
    report = json.loads((root / "reports" / f"{S1}.json").read_text())
    report["silver"]["icd10cm_map"]["conditions_with_own_codes"] = 40  # pretend the last build covered far more
    (root / "reports" / f"{S1}.json").write_text(json.dumps(report))
    monkeypatch.delenv(pipeline.ALLOW_COVERAGE_DROP_ENV, raising=False)
    with pytest.raises(pipeline.CoverageDropError, match="40 -> 4"):
        pipeline.build_snapshot(root, date.fromisoformat(S2))
    assert not (root / "reports" / f"{S2}.json").exists()
    monkeypatch.setenv(pipeline.ALLOW_COVERAGE_DROP_ENV, "test: sample is small")
    report = pipeline.build_snapshot(root, date.fromisoformat(S2))
    assert report["coverage_guard"]["allowed"] == "test: sample is small"
    assert pipeline.summary(report)["coverage_drop_allowed"]["reason"] == "test: sample is small"


def test_guard_stops_when_an_ontology_loses_every_icd10cm_xref(tmp_path, monkeypatch):
    from datetime import date
    root = tmp_path / "data"
    sample.write_sample(root / "raw")
    bare = "\n".join(l for l in sample.mondo().splitlines() if not l.startswith("xref: ICD10CM:"))
    (root / "raw" / S2 / "mondo.obo").write_text(bare.replace("2026-11-15", "2026-11-29") + "\n")
    from ndcx import acquire
    acquire.register_local(root / "raw" / S2, date.fromisoformat(S2))
    monkeypatch.delenv(pipeline.ALLOW_COVERAGE_DROP_ENV, raising=False)
    pipeline.build_snapshot(root, date.fromisoformat(S1))
    with pytest.raises(pipeline.CoverageDropError, match="mondo terms with an ICD-10-CM xref: 5 -> 0"):
        pipeline.build_snapshot(root, date.fromisoformat(S2))

def test_weekly_never_publishes_a_build_whose_drop_was_allowed():
    summary = {"bronze": {}, "coverage_drop_allowed": {"reason": "DOID split a branch", "problems": ["x: 10 -> 5"]}}
    assert weekly.compare(None, summary) == ["ICD-10-CM mapping coverage drop allowed (DOID split a branch): x: 10 -> 5"]
