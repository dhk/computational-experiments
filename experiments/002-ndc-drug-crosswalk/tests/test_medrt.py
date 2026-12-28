"""VA MED-RT: bronze XML parse, silver may_treat/may_prevent links, gold bridges and the ingredient walk."""

import json

S1, S2 = "2026-11-22", "2026-11-29"


def test_bronze_keeps_every_association_with_nested_children_as_extras(q):
    rows = q(f"select name, from_code, to_code, _extra_fields, _line_number, _source_field_count "
             f"from '$root/bronze/medrt_association/{S1}/data.parquet' order by _line_number")
    assert len(rows) == 9  # the concept element is not an association and is skipped
    assert {r[0] for r in rows} == {"may_treat", "may_prevent", "CI_with", "has_MoA"}
    assert [r[4] for r in rows] == list(range(1, 10))
    repeat = rows[2]
    assert repeat[:3] == ("may_treat", "900020", "M0900002") and repeat[5] == 9
    assert json.loads(repeat[3]) == {"qualifier": [{"namespace": "MEDRT", "name": "source", "value": "made-up"}]}
    assert all(r[3] is None for r in rows if r is not repeat)


def test_silver_keeps_only_rxnorm_to_mesh_treat_and_prevent(q):
    rows = q(f"select rxcui, relation, mesh_id, condition_name, ingredient_name, medrt_version "
             f"from '$root/silver/medrt_indication/{S1}/data.parquet' order by all")
    assert rows == [
        ("900010", "may_treat", "M0900001", "Hypertension", "Examplol", "2026.11.02"),
        ("900020", "may_treat", "M0900002", "Pain", "Alphamade", "2026.11.02"),
        ("900021", "may_prevent", "M0900003", "Stroke", "Betamade", "2026.11.02"),
        ("900026", "may_treat", "M0900004", "Diabetes Mellitus", "Gammamade", "2026.11.02"),
    ]


def test_malformed_mesh_code_is_rejected_and_contraindications_never_reach_silver(q, built):
    assert ("medrt_association", "to_code", "X12345", "mesh_id_malformed") in q(
        f"select source_table, field, value, reason from '$root/silver/rejects/{S1}/data.parquet'")
    for f in sorted((built / "silver").rglob("*.parquet")):
        assert q(f"select count(*) from (select * from '{f}') t where t::varchar like '%CI_with%' "
                 f"or t::varchar like '%M0900005%'") == [(0,)], f


def test_history_records_a_rename_an_added_and_a_dropped_link(q):
    rows = q("select rxcui, relation, mesh_id, condition_name, medrt_version, valid_from, valid_to, is_current "
             "from '$root/gold/bridge_ingredient_condition.parquet' order by rxcui, mesh_id, valid_from")
    got = [(r[0], r[1], r[2], r[3], r[4], str(r[5]), r[6] and str(r[6]), r[7]) for r in rows]
    assert ("900020", "may_treat", "M0900002", "Pain", "2026.11.02", S1, S2, False) in got
    assert ("900020", "may_treat", "M0900002", "Pain, Acute", "2026.12.07", S2, None, True) in got
    assert ("900021", "may_prevent", "M0900003", "Stroke", "2026.11.02", S1, S2, False) in got
    assert ("900021", "may_treat", "M0900001", "Hypertension", "2026.12.07", S2, None, True) in got
    assert q("select mesh_id, condition_name, has_current_link from '$root/gold/dim_condition.parquet' "
             "where mesh_id in ('M0900002', 'M0900003') order by 1") == [
        ("M0900002", "Pain, Acute", True), ("M0900003", "Stroke", False)]


def test_packages_reach_their_ingredients_without_climbing_to_other_drugs(q):
    rows = q("select ndc11, ingredient_rxcui, ingredient_tty, ingredient_name, hops "
             "from '$root/gold/bridge_ndc_ingredient.parquet' order by all")
    assert rows == [
        ("00999010130", "900010", "IN", "Examplol", 1),
        ("00999010190", "900010", "IN", "Examplol", 1),
        ("12345067801", "900020", "IN", "Alphamade", 3),  # SBD -> SCD -> SCDC -> IN
        ("12345067801", "900021", "IN", "Betamade", 3),
        ("12345067805", "900020", "IN", "Alphamade", 2),  # SCD -> SCDC -> IN
        ("12345067805", "900021", "IN", "Betamade", 2),
    ]
    # Gammamade shares the Alphamade component with another drug; no package of ours contains it.
    assert q("select count(*) from '$root/gold/bridge_ndc_ingredient.parquet' where ingredient_rxcui = '900026'") \
        == [(0,)]


def test_package_to_condition_join_reads_as_documented(q):
    rows = q("""
        select distinct i.ndc11, c.relation, c.condition_name
        from '$root/gold/bridge_ndc_ingredient.parquet' i
        join '$root/gold/bridge_ingredient_condition.parquet' c on c.rxcui = i.ingredient_rxcui and c.is_current
        where i.ndc11 = '12345067805' order by all""")
    assert rows == [("12345067805", "may_treat", "Hypertension"), ("12345067805", "may_treat", "Pain, Acute")]


def test_nested_extras_keep_repeated_and_deeper_elements():
    from xml.etree.ElementTree import fromstring
    from ndcx.bronze import _subtree
    q = fromstring("<qualifier><name>source</name><value>a</value><value>b</value>"
                   "<evidence><source>VA</source><source>FDA</source></evidence></qualifier>")
    assert _subtree(q) == {"name": "source", "value": ["a", "b"],
                           "evidence": {"source": ["VA", "FDA"]}}


def test_the_source_ledger_records_the_medrt_release_each_snapshot_read(q):
    rows = q("select snapshot_date::varchar, family, source_version from '$root/gold/fact_source_load.parquet' "
             "where source_version is not null or family = 'medrt' order by all")
    assert rows == [(S1, "medrt", "2026.11.02"), (S2, "medrt", "2026.12.07")]
