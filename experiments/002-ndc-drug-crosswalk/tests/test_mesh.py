"""NLM MeSH: bronze extract, silver concept-to-descriptor mapping, gold condition descriptors."""

from xml.etree.ElementTree import fromstring

from ndcx import mesh

S1, S2 = "2026-11-22", "2026-11-29"


def test_bronze_has_a_row_per_concept_and_per_heading_as_delivered(q):
    rows = q(f"select descriptor_ui, concept_ui, preferred_concept_yn, _line_number "
             f"from '$root/bronze/mesh_descriptor_concept/{S1}/data.parquet' where descriptor_ui = 'D900001'")
    assert rows == [("D900001", "M0900001", "Y", 1), ("D900001", "M0900011", "N", 1)]
    heads = q(f"select supplemental_record_ui, descriptor_ui, qualifier_ui "
              f"from '$root/bronze/mesh_scr_heading/{S1}/data.parquet' order by _line_number, descriptor_ui, qualifier_ui")
    assert ("C900001", "*D900004", "Q000000") in heads and ("C900001", "*D900004", None) in heads
    assert len(heads) == 5


def test_silver_maps_each_concept_to_its_descriptors(q):
    rows = q(f"select mesh_id, descriptor_id, record_type, record_ui, is_major_heading, mesh_year "
             f"from '$root/silver/mesh_concept_descriptor/{S1}/data.parquet' "
             f"where mesh_id in ('M0900001', 'M0900011', 'M0900004') order by all")
    assert rows == [
        ("M0900001", "D900001", "descriptor", "D900001", False, "2027"),
        ("M0900004", "D900004", "supplementary", "C900001", True, "2027"),  # repeated with a qualifier: kept once
        ("M0900004", "D900005", "supplementary", "C900001", False, "2027"),
        ("M0900011", "D900001", "descriptor", "D900001", False, "2027"),  # a non-preferred concept
    ]
    assert ("mesh_descriptor_concept", "descriptor_ui", "D9X", "mesh_descriptor_ui_malformed") in q(
        f"select source_table, field, value, reason from '$root/silver/rejects/{S1}/data.parquet'")


def test_concept_ids_with_seven_or_nine_digits_are_kept_and_others_rejected(q):
    # NLM's newer concept IDs have 9 digits after the M (for example M000615203).
    assert q(f"select mesh_id, descriptor_id from '$root/silver/mesh_concept_descriptor/{S1}/data.parquet' "
             f"where mesh_id = 'M000900013'") == [("M000900013", "D900003")]
    rejected = q(f"select value, reason from '$root/silver/rejects/{S1}/data.parquet' "
                 f"where reason = 'mesh_concept_ui_malformed'")
    assert rejected == [("M09X", "mesh_concept_ui_malformed")]


def test_supplementary_records_carry_over_to_a_snapshot_without_a_new_file(q):
    # The second snapshot has only a descriptor file: its mapping still holds the supplementary rows.
    assert q(f"select count(*) from '$root/silver/mesh_concept_descriptor/{S2}/data.parquet' "
             f"where record_type = 'supplementary'") == [(4,)]
    assert q("select count(*) from '$root/silver/mesh_concept_descriptor_history.parquet' "
             "where not is_current") == [(0,)]


def test_gold_conditions_roll_up_to_one_descriptor_only_when_unambiguous(q):
    rows = q("select mesh_id, mesh_descriptor_id, mesh_descriptor_name, mesh_record_type, mesh_descriptor_count "
             "from '$root/gold/dim_condition.parquet' order by mesh_id")
    assert rows == [
        ("M0900001", "D900001", "Hypertension", "descriptor", 1),
        ("M0900002", "D900002", "Pain", "descriptor", 1),
        ("M0900003", "D900003", "Stroke", "descriptor", 1),
        ("M0900004", "D900004", "Diabetes Mellitus", "supplementary", 2),  # the only major heading
        ("M0900006", None, None, "supplementary", 2),  # two headings, neither major
        ("M0900007", None, None, None, 0),  # not in MeSH
    ]
    assert q("select descriptor_id, is_primary from '$root/gold/bridge_condition_descriptor.parquet' "
             "where mesh_id = 'M0900006' order by 1") == [("D900005", False), ("D900006", False)]


def test_ingredient_links_carry_the_descriptor_on_every_version(q):
    rows = q("select mesh_id, mesh_descriptor_id, is_current from '$root/gold/bridge_ingredient_condition.parquet' "
             "where rxcui = '900020' order by valid_from")
    assert rows == [("M0900002", "D900002", False), ("M0900002", "D900002", True)]


def test_extractors_read_attributes_and_nested_names():
    rec = fromstring('<SupplementalRecord SCRClass="3"><SupplementalRecordUI>C000001</SupplementalRecordUI>'
                     "<SupplementalRecordName><String>X</String></SupplementalRecordName>"
                     "<HeadingMappedToList><HeadingMappedTo><DescriptorReferredTo><DescriptorUI>*D000001"
                     "</DescriptorUI><DescriptorName><String>Y</String></DescriptorName></DescriptorReferredTo>"
                     "</HeadingMappedTo></HeadingMappedToList>"
                     '<ConceptList><Concept PreferredConceptYN="Y"><ConceptUI>M0000001</ConceptUI>'
                     "<ConceptName><String>X</String></ConceptName></Concept></ConceptList></SupplementalRecord>")
    assert mesh.scr_concepts(rec) == [{"supplemental_record_ui": "C000001", "supplemental_record_name": "X",
                                       "scr_class": "3", "concept_ui": "M0000001", "concept_name": "X",
                                       "preferred_concept_yn": "Y"}]
    assert mesh.scr_headings(rec) == [{"supplemental_record_ui": "C000001", "descriptor_ui": "*D000001",
                                       "descriptor_name": "Y", "qualifier_ui": None, "qualifier_name": None}]
