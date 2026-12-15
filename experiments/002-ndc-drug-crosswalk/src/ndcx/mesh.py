"""Row extractors for NLM's MeSH XML, used by bronze for the ``xml_rows`` sources.

A MeSH descriptor or supplementary concept record holds dozens of nested
elements (terms, tree numbers, notes, entry combinations). The pipeline needs
only who each concept belongs to, so each extractor turns one finished record
element into a few rows of plain text:

* ``descriptor_concepts``: one row per ``Concept`` in a ``DescriptorRecord``.
* ``scr_concepts``: one row per ``Concept`` in a ``SupplementalRecord``.
* ``scr_headings``: one row per ``HeadingMappedTo`` in a ``SupplementalRecord``:
  the descriptor (and qualifier, if any) the supplementary record is indexed
  under. NLM marks a heading that is a major topic with a leading ``*`` on its
  DescriptorUI; bronze keeps it as delivered and silver splits it off.

Element and attribute names are from NLM's MeSH DTDs and data element pages
(https://www.nlm.nih.gov/mesh/xml_data_elements.html). Values are kept as
delivered; silver types and checks them.
"""

from __future__ import annotations

from collections.abc import Callable
from xml.etree.ElementTree import Element


def _text(el: Element | None, path: str) -> str | None:
    found = el.find(path) if el is not None else None
    return found.text if found is not None else None


def _concepts(record: Element) -> list[dict[str, str | None]]:
    return [{"concept_ui": _text(c, "ConceptUI"), "concept_name": _text(c, "ConceptName/String"),
             "preferred_concept_yn": c.get("PreferredConceptYN")}
            for c in record.findall("ConceptList/Concept")]


def descriptor_concepts(record: Element) -> list[dict[str, str | None]]:
    head = {"descriptor_ui": _text(record, "DescriptorUI"), "descriptor_name": _text(record, "DescriptorName/String"),
            "descriptor_class": record.get("DescriptorClass")}
    return [head | c for c in _concepts(record)]


def scr_concepts(record: Element) -> list[dict[str, str | None]]:
    head = {"supplemental_record_ui": _text(record, "SupplementalRecordUI"),
            "supplemental_record_name": _text(record, "SupplementalRecordName/String"),
            "scr_class": record.get("SCRClass")}
    return [head | c for c in _concepts(record)]


def scr_headings(record: Element) -> list[dict[str, str | None]]:
    ui = _text(record, "SupplementalRecordUI")
    return [{"supplemental_record_ui": ui,
             "descriptor_ui": _text(h, "DescriptorReferredTo/DescriptorUI"),
             "descriptor_name": _text(h, "DescriptorReferredTo/DescriptorName/String"),
             "qualifier_ui": _text(h, "QualifierReferredTo/QualifierUI"),
             "qualifier_name": _text(h, "QualifierReferredTo/QualifierName/String")}
            for h in record.findall("HeadingMappedToList/HeadingMappedTo")]


EXTRACTORS: dict[str, Callable[[Element], list[dict[str, str | None]]]] = {
    "descriptor_concepts": descriptor_concepts,
    "scr_concepts": scr_concepts,
    "scr_headings": scr_headings,
}
