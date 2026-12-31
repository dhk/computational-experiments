"""Stage the gold tables of one snapshot for a Hugging Face dataset upload, and check an upload.

    uv run ndcx --data <data root> hf-stage <snapshot> --out <empty folder> --repo <owner/name>
    uv run ndcx hf-check <staged folder> [--revision <branch or tag>]

``hf-stage`` copies ``<data>/gold/*.parquet`` to ``<out>/data/``, then writes the dataset
card (``README.md``), the agent files (``llms.txt``, ``agents/``; see
:mod:`ndcx.agent_docs`) and ``release-manifest.json`` (each file's SHA-256 and row count).
It uploads nothing. Mirrors ``fccasr hf-stage`` (Experiment 001), simplified for one source
family and no personal-name rules (labeler names are published: release decisions, 2026-12-07).

It refuses to stage, and says why, when:

* the gold files' latest snapshot is not the one asked for (the wrong ``--data``, or a build
  that hasn't finished), so the files match the BigQuery load ``bq-check`` checked;
* any gold code column holds a CPT-shaped code (AMA licence; the same pattern as silver);
* a gold column has no description in ``columns.py``;
* a table's documented primary key (``release_text.TABLES``) is not unique and non-null;
* a worked question fails or returns no columns (``agent_docs``).

A table with no rows is left out of the files and the card's ``configs``:
``datasets.load_dataset`` cannot read a Parquet file whose only row group is empty. The card
and the manifest say what was left out.

``hf-check`` reads the Hub (read only) and compares the revision with the staged manifest:
every staged file by the SHA-256 the Hub stores, omitted tables absent, no other Parquet.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

from . import agent_docs, release_text
from .bigquery import CAVEATS, CREDIT, DATASETS, DEFAULT_PROJECT, DESCRIPTIONS, NLM_STATEMENT, bq_type
from .columns import describe
from .gold import GOLD_TABLES
from .silver import CPT_SHAPED

HERE = Path(__file__).resolve().parents[2]  # experiments/002-ndc-drug-crosswalk
CARD_TEMPLATE = HERE / "huggingface" / "card.md"
DEFAULT_REPO = "davehk/ndc-drug-crosswalk"
DEFAULT_CONFIG = "ndc_wide"
TABLE_ORDER = tuple(release_text.TABLES)
assert set(TABLE_ORDER) == set(GOLD_TABLES), set(TABLE_ORDER) ^ set(GOLD_TABLES)
MANIFEST = "release-manifest.json"
MANIFEST_FORMAT = "ndcx-release"
MANIFEST_VERSION = 1
EMPTY_REASON = "no rows in this release; BigQuery keeps the empty table with its schema"


@dataclass
class Table:
    name: str
    source: Path
    rows: int
    bytes: int = 0
    sha256: str = ""
    staged: bool = True
    reason: str = ""

    @property
    def path(self) -> str:
        return f"data/{self.name}.parquet"


@dataclass
class Staged:
    out: Path
    tables: list[Table]
    snapshot: str
    repo: str
    tag: str
    commit: str | None = None
    facts: dict = field(default_factory=dict)

    @property
    def included(self) -> list[Table]:
        return [t for t in self.tables if t.staged]

    @property
    def omitted(self) -> list[Table]:
        return [t for t in self.tables if not t.staged]


def gold_files(data: Path) -> dict[str, Path]:
    return {t: Path(data) / "gold" / f"{t}.parquet" for t in TABLE_ORDER}


def _one(con, sql: str):
    return con.sql(sql).fetchone()[0]


def cpt_problems(paths: dict[str, Path]) -> list[str]:
    """CPT-shaped codes in any gold code column: hcpcs_code holds one, hcpcs_codes a '; ' list."""
    con, out = duckdb.connect(), []
    listed = "(^|; )" + CPT_SHAPED.strip("^$") + "(;|$)"
    for name, path in paths.items():
        cols = set(pq.read_schema(path).names)
        for col, pattern in (("hcpcs_code", CPT_SHAPED), ("hcpcs_codes", listed)):
            if col in cols:
                n = _one(con, f"select count(*) from read_parquet('{path}') "
                              f"where regexp_matches(coalesce({col}, ''), '{pattern}')")
                if n:
                    out.append(f"{name}.{col} holds {n:,} CPT-shaped code(s)")
    return out


def description_problems(paths: dict[str, Path]) -> list[str]:
    return [f"{name}.{f.name} has no description in ndcx/columns.py"
            for name, path in paths.items() for f in pq.read_schema(path) if not describe("gold", name, f.name)]


def key_problems(paths: dict[str, Path]) -> list[str]:
    """The card and the agent files state each table's primary key; check it holds on these files."""
    con, out = duckdb.connect(), []
    for name, path in paths.items():
        key = release_text.TABLES[name]["primary_key"]
        if not key:
            continue
        cols = ", ".join(key)
        nulls = " or ".join(f"{c} is null" for c in key)
        dup = _one(con, f"select count(*) from (select {cols} from read_parquet('{path}') "
                        f"group by all having count(*) > 1)")
        null = _one(con, f"select count(*) from read_parquet('{path}') where {nulls}")
        if dup or null:
            out.append(f"{name}: documented key ({cols}) has {dup:,} duplicated value(s) and {null:,} null row(s)")
    return out


def latest_snapshot(paths: dict[str, Path]) -> str | None:
    d = duckdb.sql(f"select max(snapshot_date) from read_parquet('{paths['fact_package_snapshot']}')").fetchone()[0]
    return d.isoformat() if d else None


def release_facts(paths: dict[str, Path], snapshot: str) -> dict:
    """Numbers the card states about this release, computed from the files."""
    con = duckdb.connect()
    p = {k: f"read_parquet('{v}')" for k, v in paths.items()}
    return {
        "snapshots": _one(con, f"select count(distinct snapshot_date) from {p['fact_package_snapshot']}"),
        "first_snapshot": str(_one(con, f"select min(snapshot_date) from {p['fact_package_snapshot']}")),
        "packages": _one(con, f"select count(*) from {p['fact_package_snapshot']} "
                              f"where snapshot_date = date '{snapshot}'"),
        "suppressed_medicaid_rows": _one(con, f"select count(*) from {p['fact_medicaid_utilisation']} "
                                              "where suppressed"),
    }


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_commit(repo_dir: Path = HERE) -> str | None:
    """The commit the stager ran from, with +dirty when the experiment folder has local changes."""
    try:
        sha = subprocess.run(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], capture_output=True,
                             text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(repo_dir), "status", "--porcelain", "--", "."],
                               capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    return sha + ("+dirty" if dirty else "")


def stage(data: Path, out: Path, snapshot: str, repo: str = DEFAULT_REPO, tag: str | None = None,
          template: Path = CARD_TEMPLATE, commit: str | None = None) -> Staged:
    data, out = Path(data), Path(out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty")
    paths = gold_files(data)
    if missing := [str(p) for p in paths.values() if not p.exists()]:
        raise SystemExit("missing gold files, run the build first:\n  " + "\n  ".join(missing))
    latest = latest_snapshot(paths)
    if latest != snapshot:
        raise SystemExit(f"the gold files' latest snapshot is {latest}, not {snapshot}: check --data, or build "
                         f"{snapshot} first")
    problems = cpt_problems(paths) + description_problems(paths) + key_problems(paths)
    if problems:
        raise SystemExit("not staged:\n  " + "\n  ".join(problems))
    # Questions run before anything is written, so a failing one leaves the folder empty.
    questions = agent_docs.run_questions(paths, snapshot)

    out.mkdir(parents=True, exist_ok=True)
    tables = []
    for name, src in paths.items():
        t = Table(name, src, pq.read_metadata(src).num_rows)
        if t.rows == 0:
            t.staged, t.reason = False, EMPTY_REASON
        else:
            dest = out / t.path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
            t.bytes, t.sha256 = dest.stat().st_size, _sha256(dest)
        tables.append(t)
    if DEFAULT_CONFIG not in {t.name for t in tables if t.staged}:
        raise SystemExit(f"the default config {DEFAULT_CONFIG} has no rows")
    s = Staged(out, tables, snapshot, repo, tag or f"snapshot-{snapshot}",
               commit if commit is not None else git_commit(), release_facts(paths, snapshot))
    (out / "README.md").write_text(render_card(s, template), encoding="utf-8")
    agent_docs.write(s, questions)
    (out / MANIFEST).write_text(json.dumps(manifest(s), indent=2) + "\n", encoding="utf-8")
    return s


def manifest(s: Staged) -> dict:
    return {
        "format": MANIFEST_FORMAT,
        "format_version": MANIFEST_VERSION,
        "snapshot": s.snapshot,
        "tag": s.tag,
        "repo": s.repo,
        "transform_commit": s.commit,
        "staged_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "bigquery_dataset": f"{DEFAULT_PROJECT}.{DATASETS['gold']}",
        "files": [{"path": t.path, "table": t.name, "rows": t.rows, "bytes": t.bytes, "sha256": t.sha256}
                  for t in s.included],
        "omitted": [{"table": t.name, "reason": t.reason} for t in s.omitted],
    }


# --- the card ---------------------------------------------------------------------------------

def size_category(n: int) -> str:
    for limit, label in ((1e3, "n<1K"), (1e4, "1K<n<10K"), (1e5, "10K<n<100K"), (1e6, "100K<n<1M"),
                         (1e7, "1M<n<10M"), (1e8, "10M<n<100M"), (1e9, "100M<n<1B")):
        if n < limit:
            return label
    return "n>1B"


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def _configs(tables: list[Table]) -> str:
    out = []
    for t in tables:
        out += [f"- config_name: {t.name}", "  data_files:", "  - split: train", f"    path: {t.path}"]
        if t.name == DEFAULT_CONFIG:
            out.append("  default: true")
    return "\n".join(out)


def _inventory(s: Staged) -> str:
    rows = ["| Config | Rows | Size | Contents |", "|---|---:|---:|---|"]
    rows += [f"| [`{t.name}`](#{t.name}) | {t.rows:,} | {t.bytes / 1e6:,.1f} MB | {_cell(DESCRIPTIONS[t.name])} |"
             for t in s.included]
    if s.omitted:
        rows += ["", "Not in this release: " + "; ".join(f"`{t.name}` ({t.reason})" for t in s.omitted) + "."]
    return "\n".join(rows)


def table_markdown(name: str) -> str:
    spec = release_text.TABLES[name]
    key = ", ".join(f"`{c}`" for c in spec["primary_key"]) or "none (one row per event)"
    lines = [f"{DESCRIPTIONS[name]}", "", f"- **Grain:** {spec['grain']}", f"- **Primary key:** {key}"]
    lines += [f"- **Joins:** {j}" for j in spec["joins"]]
    lines += [f"- **Note:** {n}" for n in spec["notes"]]
    return "\n".join(lines)


def _reference(s: Staged) -> str:
    out = []
    for t in s.included:
        schema = pq.read_schema(t.source)
        cols = ["| Column | Type | Description |", "|---|---|---|"]
        cols += [f"| `{f.name}` | {bq_type(f.type)} | {_cell(describe('gold', t.name, f.name))} |" for f in schema]
        out += [f"### {t.name}", "", table_markdown(t.name), "",
                f"<details><summary>{len(schema)} columns</summary>", "", *cols, "", "</details>", ""]
    return "\n".join(out).rstrip()


def _citation(s: Staged) -> str:
    c = release_text.CITATION
    return "\n".join(["```bibtex", f"@misc{{{c['key']}_{s.snapshot.replace('-', '_')},",
                      f"  author = {{{c['author']}}},", f"  title = {{{release_text.TITLE}}},",
                      f"  year = {{{s.snapshot[:4]}}},", f"  publisher = {{{c['publisher']}}},",
                      f"  howpublished = {{\\url{{https://huggingface.co/datasets/{s.repo}}}}},",
                      f"  note = {{Release {s.tag}; snapshot {s.snapshot}}}", "}", "```"])


def render_card(s: Staged, template: Path = CARD_TEMPLATE) -> str:
    values = {
        "title": release_text.TITLE,
        "summary": release_text.SUMMARY,
        "size_category": size_category(sum(t.rows for t in s.included)),
        "configs": _configs(s.included),
        "snapshot": s.snapshot,
        "first_snapshot": s.facts["first_snapshot"],
        "snapshots": f"{s.facts['snapshots']:,}",
        "packages": f"{s.facts['packages']:,}",
        "suppressed_medicaid_rows": f"{s.facts['suppressed_medicaid_rows']:,}",
        "repo": s.repo,
        "tag": s.tag,
        "bq_dataset": f"{DEFAULT_PROJECT}.{DATASETS['gold']}",
        "pipeline": release_text.PIPELINE_URL,
        "changelog": release_text.CHANGELOG_URL,
        "weekly_changes": release_text.WEEKLY_CHANGES_URL,
        "weekly_counts_csv": release_text.WEEKLY_CHANGES["counts_csv"],
        "rules": "\n".join(f"- {r}" for r in release_text.RULES),
        "inventory": _inventory(s),
        "reference": _reference(s),
        "sections": "\n\n".join(f"## {heading}\n\n{text}" for _, heading, text in release_text.SECTIONS),
        "credit": CREDIT,
        "nlm_statement": NLM_STATEMENT,
        "caveats": CAVEATS,
        "citation": _citation(s),
    }
    card = Path(template).read_text(encoding="utf-8")
    for key, value in values.items():
        card = card.replace("{{" + key + "}}", value)
    if "{{" in card:
        start = card.index("{{")
        raise ValueError(f"unfilled placeholder in {Path(template).name}: {card[start:card.index('}}', start) + 2]}")
    return card


# --- after the upload: compare the Hub with the manifest (read only) ---------------------------

class Hub:
    """The Hugging Face Hub HTTP API, read only. The token comes from HF_TOKEN or the file that
    ``hf auth login`` writes, and is sent only to huggingface.co. Copied from Experiment 001
    (``fccasr.release.Hub``): the experiments are separate projects."""

    base = "https://huggingface.co"

    def __init__(self, token: str | None = None):
        self.token = token or os.environ.get("HF_TOKEN") or _saved_token()

    def _get(self, url: str) -> tuple[bytes, str]:
        req = urllib.request.Request(url)
        if self.token:  # not carried to the storage host a file download redirects to
            req.add_unredirected_header("Authorization", f"Bearer {self.token}")
        with urllib.request.urlopen(req, timeout=120) as r:  # noqa: S310 - fixed https host
            return r.read(), r.headers.get("Link", "")

    def tree(self, repo: str, revision: str) -> list[dict]:
        """Every file at the revision, following the listing's pages. Each LFS file carries ``lfs.oid``,
        its SHA-256."""
        rev = urllib.parse.quote(revision, safe="")
        url, out = f"{self.base}/api/datasets/{repo}/tree/{rev}?recursive=true", []
        while url:
            body, link = self._get(url)
            out += json.loads(body)
            nxt = [p.split(";")[0].strip(" <>") for p in link.split(",") if 'rel="next"' in p]
            url = nxt[0] if nxt and nxt[0].startswith(self.base + "/") else None
        return [e for e in out if e.get("type") == "file"]

    def download(self, repo: str, revision: str, path: str) -> bytes:
        rev = urllib.parse.quote(revision, safe="")
        return self._get(f"{self.base}/datasets/{repo}/resolve/{rev}/{urllib.parse.quote(path)}")[0]


def _saved_token() -> str | None:
    home = Path(os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface")
    p = home / "token"
    return p.read_text().strip() if p.exists() else None


def hub_problems(stage_dir: Path, hub=None, revision: str = "main", repo: str | None = None) -> list[str]:
    """Problems with the Hub revision against the staged manifest: the manifest itself, byte for byte;
    every staged file by the SHA-256 the Hub stores; the card and agent files present; omitted tables
    absent; no other Parquet."""
    stage_dir = Path(stage_dir)
    local = (stage_dir / MANIFEST).read_bytes()
    m = json.loads(local)
    repo = repo or m["repo"]
    hub = hub or Hub()
    try:
        entries = {e["path"]: e for e in hub.tree(repo, revision)}
        remote = hub.download(repo, revision, MANIFEST) if MANIFEST in entries else None
    except urllib.error.HTTPError as exc:
        return [f"{repo}@{revision}: HTTP {exc.code} from the Hub; for a private repo set HF_TOKEN or run "
                "`hf auth login`"]
    problems = []
    if remote is None:
        problems.append(f"{MANIFEST} is not on the Hub")
    elif remote != local:
        problems.append(f"{MANIFEST} on the Hub differs from {stage_dir / MANIFEST}")
    for f in m["files"]:
        e = entries.get(f["path"])
        sha = ((e or {}).get("lfs") or {}).get("oid")
        if e is None:
            problems.append(f"{f['path']} is missing")
        elif sha != f["sha256"]:
            problems.append(f"{f['path']}: Hub SHA-256 {sha} is not the staged {f['sha256']}")
    for o in m["omitted"]:
        if f"data/{o['table']}.parquet" in entries:
            problems.append(f"data/{o['table']}.parquet is on the Hub but was left out of this release")
    expected = {f["path"] for f in m["files"]}
    problems += [f"{p} is on the Hub but not in the manifest" for p in sorted(entries)
                 if p.endswith(".parquet") and p not in expected]
    problems += [f"{p} is missing" for p in ("README.md", *agent_docs.FILES) if p not in entries]
    return problems
