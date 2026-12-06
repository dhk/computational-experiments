"""The prose that describes the public release, read from ``bigquery/dataset.yml``.

One source for both outputs (issue #67): BigQuery gets plain text (dataset and gold
table descriptions), the Hugging Face card gets Markdown. Column descriptions are
not here; they come from :mod:`fccasr.columns` and :mod:`fccasr.uls.columns`.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml

DATASET_YML = Path(__file__).resolve().parents[2] / "bigquery" / "dataset.yml"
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


def section_markdown(s: dict) -> str:
    parts = [" ".join(s["text"].split())]
    if s.get("bullets"):
        parts.append("\n".join(f"- {' '.join(b.split())}" for b in s["bullets"]))
    return "\n\n".join(parts)


def section_plain(s: dict) -> str:
    parts = [plain(s["text"])] + [plain(b) for b in s.get("bullets") or []]
    return " ".join(parts)


def has_table(table: str, spec: dict | None = None) -> bool:
    return table in (spec or load())["tables"]


def table_markdown(table: str, spec: dict | None = None) -> str:
    """Summary, grain, primary key and joins, as Markdown lines for the card."""
    t = (spec or load())["tables"][table]
    lines = [" ".join(t["summary"].split()), "",
             f"- **Grain:** {t['grain']}",
             f"- **Primary key:** {', '.join(f'`{k}`' for k in t['primary_key'])}"]
    lines += [f"- **Join:** {j}" for j in t.get("joins") or []]
    return "\n".join(lines)


def table_description(table: str, spec: dict | None = None) -> str:
    """The BigQuery description of a gold table: the same text as the card, plain."""
    t = (spec or load())["tables"][table]
    parts = [plain(t["summary"]), f"Grain: {plain(t['grain'])}",
             f"Primary key: {', '.join(t['primary_key'])}."]
    parts += [f"Join: {plain(j)}" for j in t.get("joins") or []]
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
