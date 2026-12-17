"""Row extractor for the CDC NCHS ICD-10-CM tabular list XML, used by bronze (``xml_rows``).

The tabular list (``icd10cm-tabular-<year>.xml`` in NCHS's "Table and Index" zip) nests
``chapter > section > diag > diag ...``. The order file already lists every code with its titles
and billable flag; the tabular list is read only for what the order file lacks: which block
(section, for example ``E08-E13``) and chapter each three-character category sits in. So the
extractor makes one row per category (a ``diag`` directly under a ``section``), carrying its
chapter and section. Element names are from NCHS's tabular XML (``chapter/name``, ``chapter/desc``,
``section/@id``, ``section/desc``, ``diag/name``, ``diag/desc``); values are kept as delivered.
"""

from __future__ import annotations

from collections.abc import Callable
from xml.etree.ElementTree import Element


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(el: Element, name: str) -> str | None:
    for c in el:
        if _local(c.tag) == name:
            return c.text
    return None


def chapter_categories(chapter: Element) -> list[dict[str, str | None]]:
    head = {"chapter_number": _child_text(chapter, "name"), "chapter_title": _child_text(chapter, "desc")}
    rows = []
    for section in chapter:
        if _local(section.tag) != "section":
            continue
        sec = {"section_id": section.get("id"), "section_title": _child_text(section, "desc")}
        for diag in section:
            if _local(diag.tag) == "diag":
                rows.append(head | sec | {"category_code": _child_text(diag, "name"),
                                          "category_title": _child_text(diag, "desc")})
    return rows


EXTRACTORS: dict[str, Callable[[Element], list[dict[str, str | None]]]] = {
    "icd10cm_chapter": chapter_categories,
}
