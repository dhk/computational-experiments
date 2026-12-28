"""Row extractors for line-oriented files, used by bronze for the ``line_rows`` sources.

* ``obo_tags``: the OBO 1.2 flat-file format that the Human Disease Ontology (DOID) and Mondo
  publish. One row per tag line (``xref: ICD10CM:E11.9``) inside a ``[Term]`` stanza, so nothing
  in a term is lost and silver picks the tags it needs (``name``, ``is_obsolete``, ``xref``,
  ``is_a``). ``[Typedef]`` and ``[Instance]`` stanzas and the header are skipped, except the
  header's ``data-version``, which every row carries as ``ontology_version``.
* ``icd10cm_order``: the CDC NCHS ICD-10-CM order file, fixed width, in the layout NCHS
  documents with its order files: order number in positions 1-5, the code
  without its dot in 7-13, a flag in 15 (1 for a billable code, 0 for a header), the short title in
  17-76 and the long title from 78.

An OBO tag line is ``tag: value {qualifiers} ! comment``. Bronze keeps the value, the qualifier
block without its braces and the comment apart, as delivered; silver reads them. Mondo uses the
qualifier block to say whether a cross-reference is an equivalence (``source="MONDO:equivalentTo"``)
or only a link someone recorded, which silver keeps.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator

Row = dict[str, str | None]

_TAG = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):\s?(.*)$")
_QUOTED_TAGS = ("def", "synonym", "comment", "name", "remark")  # free text: "!" and "{" may be part of it
_PLAIN_TEXT_TAGS = ("comment", "name", "remark")  # unquoted free text: a trailing {...} is part of it


def _split_value(tag: str, rest: str) -> tuple[str, str | None, str | None]:
    """``value {qualifiers} ! comment`` -> (value, qualifiers, comment). OBO escapes are kept as delivered."""
    comment = None
    if tag not in _QUOTED_TAGS and " ! " in rest:
        rest, comment = rest.split(" ! ", 1)
    qualifiers = None
    stripped = rest.rstrip()
    if tag not in _PLAIN_TEXT_TAGS and stripped.endswith("}") and " {" in stripped:
        i = stripped.rfind(" {")
        if stripped.count('"', 0, i) % 2 == 0:  # the brace opens outside any quoted text
            qualifiers, stripped = stripped[i + 2:-1], stripped[:i]
    return stripped, qualifiers, comment


def obo_tags(lines: Iterable[str]) -> Iterator[tuple[int, Row]]:
    version = None
    term_id = None
    in_term = False
    for n, raw in enumerate(lines, 1):
        line = raw.rstrip("\r\n")
        if line.startswith("["):
            in_term = line.strip() == "[Term]"
            term_id = None
            continue
        m = _TAG.match(line)
        if not m:
            continue  # blank lines and anything not tag: value
        tag, rest = m.group(1), m.group(2)
        if not in_term:
            if tag == "data-version" and version is None:
                version = rest.strip()
            continue
        value, qualifiers, comment = _split_value(tag, rest)
        if tag == "id":
            term_id = value.strip()
        yield n, {"ontology_version": version, "term_id": term_id, "tag": tag, "value": value,
                  "qualifiers": qualifiers, "comment": comment}


def icd10cm_order(lines: Iterable[str]) -> Iterator[tuple[int, Row]]:
    for n, raw in enumerate(lines, 1):
        line = raw.rstrip("\r\n")
        if not line.strip():
            continue
        yield n, {"order_number": line[0:5].strip() or None, "code": line[6:13].strip() or None,
                  "header_flag": line[14:15].strip() or None, "short_description": line[16:76].strip() or None,
                  "long_description": line[77:].strip() or None}


LINE_EXTRACTORS: dict[str, Callable[[Iterable[str]], Iterator[tuple[int, Row]]]] = {
    "obo_tags": obo_tags,
    "icd10cm_order": icd10cm_order,
}

OPTIONAL_COLUMNS: dict[str, tuple[str, ...]] = {
    "obo_tags": ("qualifiers", "comment"),  # most tag lines have neither, and a small file may have none
}
