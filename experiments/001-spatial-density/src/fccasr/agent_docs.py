"""The documentation layer written for AI agents, staged beside the Hugging Face card.

The card is for people. Agents get three files, written by ``fccasr hf-stage`` from
the same sources as the card and the BigQuery descriptions (``bigquery/dataset.yml``
and the column files), so the three audiences never read different facts:

* ``llms.txt``: the index, in the shape https://llmstxt.org proposes (an H1, a
  one-paragraph summary, the rules, then lists of links). Links are pinned to the
  release tag.
* ``agents/CONTEXT.md``: everything an agent needs in one fetch: rules, where the
  data is, every table with grain, keys, joins, notes and columns, the worked
  questions with their results on this release, and the limitations.
* ``agents/semantics.json``: the same content as data, for programs and for vendors
  who build their own semantic layer on top (see ``vendors/`` once that lands).

Worked questions are run on the release's own files when staging; a query that fails
stops the stage, so a published example is always one that ran (Doc Watson's
"verified": exercised, with the engine and release recorded).
"""

from __future__ import annotations

import datetime as dt
import decimal
import json
from pathlib import Path
from typing import TYPE_CHECKING

import duckdb
import pyarrow.parquet as pq

from . import release_text
from .bigquery import DEFAULT_PROJECT, GOLD_DATASET, bq_type

if TYPE_CHECKING:  # pragma: no cover
    from .huggingface import Staged

FORMAT = "fccasr-agent-context"
FORMAT_VERSION = 1
MAX_RESULT_ROWS = 10
# A worked question publishes its result rows, so it may not return a column that can
# name a person (even blanked) or hold contact details.
NAME_COLUMNS = {"entity_name", "licensee_name"}
FILES = ("llms.txt", "agents/CONTEXT.md", "agents/semantics.json")


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


def render_sql(sql: str, asr_snapshot: str, uls_snapshot: str) -> str:
    return sql.replace("{asr_snapshot}", asr_snapshot).replace("{uls_snapshot}", uls_snapshot).strip()


def _json_value(v):
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    return v


def run_questions(paths: dict[str, Path], asr_snapshot: str, uls_snapshot: str,
                  spec: dict | None = None) -> list[dict]:
    """Run every worked question on the given Parquet files, one view per table name."""
    spec = spec or release_text.load()
    con = duckdb.connect()
    for name, path in paths.items():
        con.execute(f"create view {name} as select * from read_parquet('{path}')")
    out = []
    for q in spec["agents"]["questions"]:
        sql = render_sql(q["sql"], asr_snapshot, uls_snapshot)
        try:
            rel = con.sql(sql)
            columns, rows = rel.columns, rel.fetchall()
        except duckdb.Error as exc:
            raise SystemExit(f"worked question {q['id']} failed, nothing staged as verified:\n{exc}") from exc
        from .huggingface import PRIVATE_COLUMNS  # avoid an import cycle

        if bad := sorted(set(columns) & (NAME_COLUMNS | PRIVATE_COLUMNS)):
            raise SystemExit(f"worked question {q['id']} returns {bad}; results are published, so it may not")
        out.append({"id": q["id"], "question": _one_line(q["question"]), "sql": sql, "columns": columns,
                    "rows": [[_json_value(v) for v in r] for r in rows[:MAX_RESULT_ROWS]],
                    "row_count": len(rows)})
    return out


def _urls(repo: str, tag: str) -> tuple[str, str]:
    return f"https://huggingface.co/datasets/{repo}", f"https://huggingface.co/datasets/{repo}/resolve/{tag}"


def semantics(s: Staged, repo: str, tag: str, has_manifest: bool, questions: list[dict]) -> dict:
    """The agent context as data. Column text comes from the column files, table text from dataset.yml."""
    from .huggingface import describe  # avoid an import cycle

    spec = release_text.load()
    page, files = _urls(repo, tag)
    staged_columns = {t.name: set(pq.read_schema(t.source).names) for t in s.tables}

    def has_column(ref: str) -> bool:
        table, _, column = ref.partition(".")
        return column in staged_columns.get(table, set())

    tables = {}
    for t in s.tables:
        entry = spec["tables"][t.name]
        tables[t.name] = {
            "group": t.group,
            "summary": release_text.plain(entry["summary"]),
            "grain": release_text.plain(entry["grain"]),
            "primary_key": list(entry["primary_key"]),
            "joins": [release_text.plain(j) for j in entry.get("joins") or []],
            "notes": [release_text.plain(n) for n in release_text.table_notes(t.name, spec, has_column)],
            "rows": t.rows,
            "in_release": t.staged,
            "omitted_reason": t.reason or None,
            "hugging_face_file": f"{files}/{t.path}" if t.staged else None,
            "bigquery_table": f"{DEFAULT_PROJECT}.{GOLD_DATASET}.{t.name}",
            "columns": [{"name": f.name, "type": bq_type(f.type), "description": describe(t.name, f.name)}
                        for f in pq.read_schema(t.source)],
        }
    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "title": spec["title"],
        "summary": release_text.plain(spec["summary"]),
        "release": {"tag": tag, "asr_snapshot": s.asr_snapshot, "uls_snapshot": s.uls_snapshot,
                    "manifest": f"{files}/release-manifest.json" if has_manifest else None},
        "locations": {"hugging_face": page, "hugging_face_files": files,
                      "bigquery_dataset": f"{DEFAULT_PROJECT}.{GOLD_DATASET}",
                      "pipeline": "https://github.com/dhk/computational-experiments/tree/main/experiments/001-spatial-density",
                      "map": "https://fcc-wireless.dhk.io/"},
        "licence": "CC-BY-4.0",
        "rules": [release_text.plain(r) for r in spec["agents"]["rules"]],
        "sections": {x["key"]: {"heading": x["heading"], "text": release_text.section_plain(x, has_column)}
                     for x in spec["sections"]},
        "tables": tables,
        "questions": [q | {"verified": {"engine": f"duckdb {duckdb.__version__}", "release": tag}}
                      for q in questions],
    }


def _md_cell(v) -> str:
    if v is None:
        return "null"
    if isinstance(v, float):
        return f"{v:,.1f}"
    if isinstance(v, int) and not isinstance(v, bool):
        return f"{v:,}"
    return str(v).replace("|", "\\|")


def context_markdown(sem: dict, has_column=release_text.bigquery_has_column) -> str:
    spec = release_text.load()
    rel, loc = sem["release"], sem["locations"]
    lines = [
        f"# {sem['title']} (context for AI agents)", "",
        f"Release `{rel['tag']}`: FCC ASR snapshot {rel['asr_snapshot']}, ULS snapshot {rel['uls_snapshot']}. "
        "Generated by `fccasr hf-stage` from the same sources as the dataset card and the BigQuery "
        "descriptions; where they differ, this file is stale. Read every rule before writing a query.", "",
        "## Rules", "",
        *[f"- {r}" for r in spec["agents"]["rules"]], "",
        "## Where the data is", "",
        f"- **Hugging Face:** {loc['hugging_face']} (pin `revision=\"{rel['tag']}\"`). Files: `data/asr/<table>.parquet` "
        "and `data/uls/<table>.parquet`.",
        f"- **BigQuery:** `{loc['bigquery_dataset']}.<table>`, same tables and descriptions.",
        f"- **Pipeline:** {loc['pipeline']}",
    ]
    if rel["manifest"]:
        lines.append(f"- **Release manifest:** {rel['manifest']} (file hashes, row counts, source archives)")
    lines += ["", "The worked questions below use bare table names. In BigQuery, prefix each with the dataset. "
              "In DuckDB, create a view per table first:", "", "```sql"]
    lines += [f"create view {name} as select * from 'hf://datasets/{loc['hugging_face'].rsplit('/datasets/', 1)[1]}"
              f"@{rel['tag']}/data/{t['group']}/{name}.parquet';"
              for name, t in sem["tables"].items() if t["in_release"]]
    lines += ["```", "", "## Tables", ""]
    for name, t in sem["tables"].items():
        status = f"{t['rows']:,} rows" if t["in_release"] else f"not in this release: {t['omitted_reason']}"
        lines += [f"### {name} ({status})", "", release_text.table_markdown(name, has_column=has_column), "",
                  "Columns (name, type, meaning):", ""]
        lines += [f"- `{c['name']}` {c['type']}: {c['description']}" for c in t["columns"]]
        lines.append("")
    lines += ["## Worked questions", "",
              f"Each query ran on this release's files in {sem['questions'][0]['verified']['engine'] if sem['questions'] else 'DuckDB'} "
              "when it was staged; the result is shown as it came back. The same SQL is written for BigQuery "
              "standard SQL but was not run there by the stager.", ""]
    for q in sem["questions"]:
        lines += [f"### {q['question']}", "", f"`{q['id']}`", "", "```sql", q["sql"], "```", ""]
        more = f", first {len(q['rows'])} shown" if q["row_count"] > len(q["rows"]) else ""
        noun = "row" if q["row_count"] == 1 else "rows"
        lines += [f"Result ({q['row_count']:,} {noun}{more}):", "",
                  "| " + " | ".join(q["columns"]) + " |", "|" + "---|" * len(q["columns"])]
        lines += ["| " + " | ".join(_md_cell(v) for v in r) + " |" for r in q["rows"]]
        lines.append("")
    lines += ["## Provenance, privacy and limits", ""]
    for x in spec["sections"]:
        lines += [f"### {x['heading']}", "", release_text.section_markdown(x, has_column), ""]
    return "\n".join(lines).rstrip() + "\n"


def llms_txt(sem: dict) -> str:
    rel, loc = sem["release"], sem["locations"]
    files = loc["hugging_face_files"]
    lines = [f"# {sem['title']}", "", f"> {sem['summary']}", "",
             f"Release `{rel['tag']}` (FCC ASR snapshot {rel['asr_snapshot']}, ULS snapshot {rel['uls_snapshot']}). "
             "Licence CC BY 4.0. Rules for every query:", ""]
    lines += [f"- {_one_line(r)}" for r in release_text.load()["agents"]["rules"]]
    lines += ["", "## Context", "",
              f"- [Agent context]({files}/agents/CONTEXT.md): rules, every table with grain, keys, joins, notes "
              "and columns, worked questions with results, limitations. Start here.",
              f"- [Semantics as JSON]({files}/agents/semantics.json): the same content as data.",
              f"- [Dataset card]({files}/README.md): the human-readable version."]
    if rel["manifest"]:
        lines.append(f"- [Release manifest]({rel['manifest']}): file hashes, row counts and source archives.")
    lines += ["", "## Data", ""]
    lines += [f"- [{name}]({t['hugging_face_file']}): {t['summary']} {t['rows']:,} rows."
              for name, t in sem["tables"].items() if t["in_release"]]
    lines += ["", "## Optional", "",
              f"- BigQuery dataset `{loc['bigquery_dataset']}`: same tables and descriptions, for SQL at scale.",
              f"- [Pipeline source]({loc['pipeline']}): how every table is built from the FCC files.",
              f"- [Map]({loc['map']}): towers and microwave links on a map."]
    return "\n".join(lines) + "\n"


def write(s: Staged, repo: str, tag: str, has_manifest: bool = False) -> list[Path]:
    """Write llms.txt, agents/CONTEXT.md and agents/semantics.json into the staged folder."""
    paths = {t.name: t.source for t in s.tables}
    questions = run_questions(paths, s.asr_snapshot, s.uls_snapshot)
    sem = semantics(s, repo, tag, has_manifest, questions)
    staged_columns = {t.name: set(pq.read_schema(t.source).names) for t in s.tables}

    def has_column(ref: str) -> bool:
        table, _, column = ref.partition(".")
        return column in staged_columns.get(table, set())

    out = Path(s.out)
    (out / "agents").mkdir(parents=True, exist_ok=True)
    texts = {"llms.txt": llms_txt(sem), "agents/CONTEXT.md": context_markdown(sem, has_column),
             "agents/semantics.json": json.dumps(sem, indent=2, ensure_ascii=False) + "\n"}
    for rel, text in texts.items():
        (out / rel).write_text(text, encoding="utf-8")
    return [out / f for f in FILES]
