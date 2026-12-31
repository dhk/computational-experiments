"""The documentation written for AI agents, staged beside the Hugging Face card.

Same shape as Experiment 001 (``fccasr.agent_docs``; design note
``experiments/001-spatial-density/docs/design/001-agent-context.md``, Doc Watson standard
0.3.0). The card is for people; agents get three files written from the same sources as
the card and the BigQuery descriptions (``release_text.py``, ``columns.py``,
``bigquery.DESCRIPTIONS``), so the audiences never read different facts:

* ``llms.txt``: the index, in the shape https://llmstxt.org proposes. Links pin the release tag.
* ``agents/CONTEXT.md``: everything an agent needs in one fetch: rules, where the data is,
  every table with grain, keys, joins, notes and columns, the worked questions with their
  results on this release, and the limits.
* ``agents/semantics.json``: the same content as data, versioned by ``format``/``format_version``.

Every worked question runs on the release's own files when staging; one that fails stops the
stage, so a published example is always one that ran (Doc Watson's "verified").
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
from .bigquery import CAVEATS, CREDIT, DATASETS, DEFAULT_PROJECT, DESCRIPTIONS, NLM_STATEMENT, bq_type
from .columns import describe

if TYPE_CHECKING:  # pragma: no cover
    from .huggingface import Staged

FORMAT = "ndcx-agent-context"
FORMAT_VERSION = 1
MAX_RESULT_ROWS = 10
FILES = ("llms.txt", "agents/CONTEXT.md", "agents/semantics.json")


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


def render_sql(sql: str, snapshot: str) -> str:
    return sql.replace("{snapshot}", snapshot).strip()


def _json_value(v):
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    return v


def run_questions(paths: dict[str, Path], snapshot: str, questions=release_text.QUESTIONS) -> list[dict]:
    """Run every worked question on the given Parquet files, one view per table name."""
    con = duckdb.connect()
    for name, path in paths.items():
        con.execute(f"create view {name} as select * from read_parquet('{path}')")
    out = []
    for q in questions:
        sql = render_sql(q["sql"], snapshot)
        try:
            rel = con.sql(sql)
            columns, rows = rel.columns, rel.fetchall()
        except duckdb.Error as exc:
            raise SystemExit(f"worked question {q['id']} failed, nothing staged:\n{exc}") from exc
        out.append({"id": q["id"], "question": _one_line(q["question"]), "sql": sql, "columns": columns,
                    "rows": [[_json_value(v) for v in r] for r in rows[:MAX_RESULT_ROWS]],
                    "row_count": len(rows)})
    return out


def _urls(repo: str, tag: str) -> tuple[str, str]:
    return f"https://huggingface.co/datasets/{repo}", f"https://huggingface.co/datasets/{repo}/resolve/{tag}"


def semantics(s: Staged, questions: list[dict]) -> dict:
    page, files = _urls(s.repo, s.tag)
    gold = f"{DEFAULT_PROJECT}.{DATASETS['gold']}"
    tables = {}
    for t in s.tables:
        spec = release_text.TABLES[t.name]
        tables[t.name] = {
            "summary": DESCRIPTIONS[t.name],
            "grain": spec["grain"],
            "primary_key": list(spec["primary_key"]),
            "joins": list(spec["joins"]),
            "notes": list(spec["notes"]),
            "rows": t.rows,
            "in_release": t.staged,
            "omitted_reason": t.reason or None,
            "hugging_face_file": f"{files}/{t.path}" if t.staged else None,
            "bigquery_table": f"{gold}.{t.name}",
            "columns": [{"name": f.name, "type": bq_type(f.type), "description": describe("gold", t.name, f.name)}
                        for f in pq.read_schema(t.source)],
        }
    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "title": release_text.TITLE,
        "summary": release_text.SUMMARY,
        "release": {"tag": s.tag, "snapshot": s.snapshot, "manifest": f"{files}/release-manifest.json"},
        "locations": {"hugging_face": page, "hugging_face_files": files, "bigquery_dataset": gold,
                      "bigquery_silver_dataset": f"{DEFAULT_PROJECT}.{DATASETS['silver']}",
                      "pipeline": release_text.PIPELINE_URL,
                      "weekly_changes": dict(release_text.WEEKLY_CHANGES)},
        "licence": "CC-BY-4.0",
        "credit": CREDIT,
        "nlm_statement": NLM_STATEMENT,
        "caveats": CAVEATS,
        "rules": list(release_text.RULES),
        "sections": {key: {"heading": heading, "text": text} for key, heading, text in release_text.SECTIONS},
        "tables": tables,
        "questions": [q | {"verified": {"engine": f"duckdb {duckdb.__version__}", "release": s.tag}}
                      for q in questions],
    }


def _md_cell(v) -> str:
    if v is None:
        return "null"
    if isinstance(v, float):
        return f"{v:,.4f}".rstrip("0").rstrip(".")
    if isinstance(v, int) and not isinstance(v, bool):
        return f"{v:,}"
    return str(v).replace("|", "\\|")


def context_markdown(sem: dict) -> str:
    from .huggingface import table_markdown  # avoid an import cycle

    rel, loc = sem["release"], sem["locations"]
    repo = loc["hugging_face"].rsplit("/datasets/", 1)[1]
    lines = [
        f"# {sem['title']} (context for AI agents)", "",
        f"Release `{rel['tag']}`, snapshot {rel['snapshot']}. Generated by `ndcx hf-stage` from the same sources "
        "as the dataset card and the BigQuery descriptions; where they differ, this file is stale. Read every "
        "rule before writing a query.", "",
        "## Rules", "",
        *[f"- {r}" for r in sem["rules"]], "",
        "## Where the data is", "",
        f"- **Hugging Face:** {loc['hugging_face']} (pin `revision=\"{rel['tag']}\"`). Files: `data/<table>.parquet`.",
        f"- **BigQuery:** `{loc['bigquery_dataset']}.<table>`, same tables and descriptions, plus `*_current` views "
        f"that apply the is_current filter. Silver (typed source tables and histories) is in "
        f"`{loc['bigquery_silver_dataset']}`.",
        f"- **Release manifest:** {rel['manifest']} (file hashes and row counts)",
        f"- **Pipeline:** {loc['pipeline']}",
        f"- **Weekly changes:** {loc['weekly_changes']['index_markdown']} lists every week; each week is "
        f"`{loc['weekly_changes']['week_markdown']}` (summary and tables), `.csv` (every change, one row each, "
        f"keyed by event_id and code) and `.json`. Counts for all weeks: {loc['weekly_changes']['counts_csv']}. "
        "Use them for change over time; the tables above hold each snapshot's state.",
        "", "The worked questions below use bare table names. In BigQuery, prefix each with the dataset. "
        "In DuckDB, create a view per table first:", "", "```sql",
    ]
    lines += [f"create view {name} as select * from 'hf://datasets/{repo}@{rel['tag']}/data/{name}.parquet';"
              for name, t in sem["tables"].items() if t["in_release"]]
    lines += ["```", "", "## Tables", ""]
    for name, t in sem["tables"].items():
        status = f"{t['rows']:,} rows" if t["in_release"] else f"not in this release: {t['omitted_reason']}"
        lines += [f"### {name} ({status})", "", table_markdown(name), "", "Columns (name, type, meaning):", ""]
        lines += [f"- `{c['name']}` {c['type']}: {c['description']}" for c in t["columns"]]
        lines.append("")
    engine = sem["questions"][0]["verified"]["engine"] if sem["questions"] else "DuckDB"
    lines += ["## Worked questions", "",
              f"Each query ran on this release's files in {engine} when it was staged; the result is shown as it "
              "came back. The SQL uses functions BigQuery also has, but the stager did not run it there.", ""]
    for q in sem["questions"]:
        lines += [f"### {q['question']}", "", f"`{q['id']}`", "", "```sql", q["sql"], "```", ""]
        more = f", first {len(q['rows'])} shown" if q["row_count"] > len(q["rows"]) else ""
        noun = "row" if q["row_count"] == 1 else "rows"
        lines += [f"Result ({q['row_count']:,} {noun}{more}):", ""]
        if q["rows"]:
            lines += ["| " + " | ".join(q["columns"]) + " |", "|" + "---|" * len(q["columns"])]
            lines += ["| " + " | ".join(_md_cell(v) for v in r) + " |" for r in q["rows"]]
            lines.append("")
    lines += ["## Sources, withholding and limits", ""]
    for x in sem["sections"].values():
        lines += [f"### {x['heading']}", "", x["text"], ""]
    lines += ["### Licence and credit", "", f"CC BY 4.0. Credit: {sem['credit']}.", "", sem["nlm_statement"], "",
              sem["caveats"], ""]
    return "\n".join(lines).rstrip() + "\n"


def llms_txt(sem: dict) -> str:
    rel, loc = sem["release"], sem["locations"]
    files = loc["hugging_face_files"]
    lines = [f"# {sem['title']}", "", f"> {sem['summary']}", "",
             f"Release `{rel['tag']}` (snapshot {rel['snapshot']}). Licence CC BY 4.0. Rules for every query:", ""]
    lines += [f"- {_one_line(r)}" for r in sem["rules"]]
    lines += ["", "## Context", "",
              f"- [Agent context]({files}/agents/CONTEXT.md): rules, every table with grain, keys, joins, notes "
              "and columns, worked questions with results, limits. Start here.",
              f"- [Semantics as JSON]({files}/agents/semantics.json): the same content as data.",
              f"- [Dataset card]({files}/README.md): the human-readable version.",
              f"- [Release manifest]({rel['manifest']}): file hashes and row counts.",
              "", "## Data", ""]
    lines += [f"- [{name}]({t['hugging_face_file']}): {t['summary']} {t['rows']:,} rows."
              for name, t in sem["tables"].items() if t["in_release"]]
    wc = loc["weekly_changes"]
    lines += ["", "## Weekly changes", "",
              f"- [What changed, week by week]({wc['index_markdown']}): one entry per snapshot, each with a written "
              "summary and tables of what is new, changed or no longer listed (products, packages, NADAC prices, "
              "RxNorm and class links, Medicaid quarters, conditions).",
              f"- [Counts for every week as CSV]({wc['counts_csv']}): one row per week and change type, for time series.",
              f"- One week: `{wc['week_markdown']}` (text and tables), `{wc['week_csv']}` (every change, one row "
              f"each) and `{wc['week_json']}` (the full report). [How the counts work]({wc['methods']}).",
              "", "## Optional", "",
              f"- BigQuery dataset `{loc['bigquery_dataset']}`: same tables and descriptions, for SQL at scale.",
              f"- [Pipeline source]({loc['pipeline']}): how every table is built from the government files."]
    return "\n".join(lines) + "\n"


def write(s: Staged, questions: list[dict]) -> list[Path]:
    """Write llms.txt, agents/CONTEXT.md and agents/semantics.json into the staged folder."""
    sem = semantics(s, questions)
    out = Path(s.out)
    (out / "agents").mkdir(parents=True, exist_ok=True)
    texts = {"llms.txt": llms_txt(sem), "agents/CONTEXT.md": context_markdown(sem),
             "agents/semantics.json": json.dumps(sem, indent=2, ensure_ascii=False) + "\n"}
    for rel, text in texts.items():
        (out / rel).write_text(text, encoding="utf-8")
    return [out / f for f in FILES]
