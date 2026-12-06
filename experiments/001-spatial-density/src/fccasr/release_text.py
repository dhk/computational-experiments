"""The prose that describes the public release, read from ``bigquery/dataset.yml``.

One source for both outputs (issue #67): BigQuery gets plain text (dataset and gold
table descriptions), the Hugging Face card gets Markdown. Column descriptions are
not here; they come from :mod:`fccasr.columns` and :mod:`fccasr.uls.columns`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

import yaml

DATASET_YML = Path(__file__).resolve().parents[2] / "bigquery" / "dataset.yml"
GOLD_SCHEMA_DIR = Path(__file__).resolve().parents[2] / "bigquery" / "schema" / "gold"
MAX_TABLE_DESCRIPTION = 16384  # BigQuery's limit on a table or dataset description
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")


@lru_cache(maxsize=None)
def load(path: Path = DATASET_YML) -> dict:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def plain(md: str) -> str:
    """Light Markdown to plain text: ``[text](url)`` -> ``text (url)``, backticks dropped."""
    out = _LINK.sub(lambda m: m.group(1) if m.group(1) in m.group(2) else f"{m.group(1)} ({m.group(2)})", md)
    return " ".join(out.replace("`", "").split())


def section(key: str, spec: dict | None = None) -> dict:
    spec = spec or load()
    for s in spec["sections"]:
        if s["key"] == key:
            return s
    raise KeyError(key)


@lru_cache(maxsize=None)
def _gold_columns(table: str) -> frozenset[str]:
    path = GOLD_SCHEMA_DIR / f"{table}.json"
    return frozenset(c["name"] for c in json.loads(path.read_text())) if path.exists() else frozenset()


def bigquery_has_column(ref: str) -> bool:
    """Whether ``table.column`` is in the checked-in gold schema (what BigQuery has)."""
    table, _, column = ref.partition(".")
    return column in _gold_columns(table)


HasColumn = Callable[[str], bool]


def _items(items: list | None, has_column: HasColumn) -> list[str]:
    """Strings, or mappings with ``text`` and ``requires``, keeping those whose columns all exist."""
    out = []
    for b in items or []:
        if isinstance(b, dict):
            if not all(has_column(r) for r in b["requires"]):
                continue
            b = b["text"]
        out.append(" ".join(b.split()))
    return out


def bullets(s: dict, has_column: HasColumn = bigquery_has_column) -> list[str]:
    """A section's bullets, leaving out any whose ``requires`` columns are not all there."""
    return _items(s.get("bullets"), has_column)


def table_notes(table: str, spec: dict | None = None, has_column: HasColumn = bigquery_has_column) -> list[str]:
    """What to watch for when querying a gold table (its ``notes``), for the card, BigQuery and agents."""
    return _items((spec or load())["tables"][table].get("notes"), has_column)


def section_markdown(s: dict, has_column: HasColumn = bigquery_has_column) -> str:
    parts = [" ".join(s["text"].split())]
    if items := bullets(s, has_column):
        parts.append("\n".join(f"- {b}" for b in items))
    return "\n\n".join(parts)


def section_plain(s: dict, has_column: HasColumn = bigquery_has_column) -> str:
    return " ".join([plain(s["text"])] + [plain(b) for b in bullets(s, has_column)])


def has_table(table: str, spec: dict | None = None) -> bool:
    return table in (spec or load())["tables"]


def table_markdown(table: str, spec: dict | None = None, has_column: HasColumn = bigquery_has_column) -> str:
    """Summary, grain, primary key, joins and notes, as Markdown lines for the card."""
    t = (spec or load())["tables"][table]
    lines = [" ".join(t["summary"].split()), "",
             f"- **Grain:** {t['grain']}",
             f"- **Primary key:** {', '.join(f'`{k}`' for k in t['primary_key'])}"]
    lines += [f"- **Join:** {j}" for j in t.get("joins") or []]
    lines += [f"- **Note:** {n}" for n in table_notes(table, spec, has_column)]
    return "\n".join(lines)


def table_description(table: str, spec: dict | None = None) -> str:
    """The BigQuery description of a gold table: the same text as the card, plain."""
    spec = spec or load()
    t = spec["tables"][table]
    parts = [plain(t["summary"]), f"Grain: {plain(t['grain'])}",
             f"Primary key: {', '.join(t['primary_key'])}."]
    parts += [f"Join: {plain(j)}" for j in t.get("joins") or []]
    parts += [f"Note: {plain(n)}" for n in table_notes(table, spec)]
    return " ".join(parts).replace('"', "'")


def dataset_description(layer: str, spec: dict | None = None) -> str:
    """The BigQuery description of the public silver or gold dataset."""
    spec = spec or load()
    lead = {"gold": "Analysis tables (gold): ASR and ULS star schema, ULS tables prefixed uls_.",
            "silver": "Typed source records (silver): every FCC ASR and ULS record type without contact "
                      "details, ULS tables prefixed uls_, and SCD Type 2 histories."}[layer]
    parts = [f"{spec['title']}. {lead}", plain(spec["summary"])]
    parts += [f"{s['heading']}: {section_plain(s)}" for s in spec["sections"] if s["key"] != "azimuth" or layer == "gold"]
    text = " ".join(parts)
    assert len(text) <= MAX_TABLE_DESCRIPTION, len(text)
    return text
