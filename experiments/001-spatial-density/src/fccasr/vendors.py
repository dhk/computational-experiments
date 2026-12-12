"""Vendor extension point: a vendor's own semantic, ontology or context documents and views.

    uv run fccasr --data <data root> vendor-run <name> --out <empty folder>
    uv run fccasr vendor-check [<name> ...]

A vendor adds a folder ``vendors/<name>/`` on a branch: a ``vendor.yml`` manifest, any
documents in any format (copied through untouched), and optionally SQL files, each one
``select`` that defines a view. What is fixed and what is free:

* **Fixed, the data boundary.** A run reads only the public layers: gold always, and
  silver when the manifest asks for ``stage: silver``. Never bronze, never raw. Inputs
  are re-checked before anything runs: no contact column, no person-name part that is
  set, and no owner or licensee name on a row whose withheld flag is set, or, in a
  table with no flag, where the type is Individual or not given (DHK's
  rule, PR 44). The
  DuckDB connection is locked to exactly those files: no other file, no network, no
  extension, no settings change.
* **Fixed, downstream guidelines.** ``vendors/GUIDELINES.md`` (licence, credit, no
  re-identification, filings not a survey) goes into every output.
* **Free, everything in the vendor's folder.** Document formats, view logic and names.

A run writes ``<out>/<name>/``: ``views/<view>.parquet``, ``docs/`` (the vendor's
documents, byte for byte), ``GUIDELINES.md``, ``context/`` (this release's agent
context, when given), and ``run.json`` (the input tables a view names, with row counts;
outputs with hashes; engine; commit). The release manifest holds the input file hashes. It publishes nothing; where a vendor view goes is DHK's decision.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import pyarrow.parquet as pq
import yaml

from .gold import GOLD_TABLES as ASR_GOLD
from .silver import PERSON_NAME_FIELDS
from .uls.gold import GOLD_TABLES as ULS_GOLD

EXP = Path(__file__).resolve().parents[2]
VENDORS = EXP / "vendors"
GUIDELINES = VENDORS / "GUIDELINES.md"
STAGES = ("gold", "silver")  # the earliest public layer a vendor may read; gold is always included
NAME = re.compile(r"^[a-z][a-z0-9_-]{1,40}$")
VIEW_NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
MANIFEST_KEYS = {"name", "title", "maintainer", "description", "stage", "documents", "views", "licence"}
# Contact columns live only in bronze (silver.BRONZE_ONLY, uls.silver.BRONZE_ONLY); a run
# refuses any input or view that has one. ``zip_code`` is not here because gold's
# dim_structure.zip_code is the structure's site, which is published.
CONTACT_COLUMNS = {"phone", "fax", "email", "internet_address", "street_address", "street_address2", "po_box"}
# The attention line is published only where its name is (PR 84): with a withheld flag it is
# refused on rows whose flag is set; in a table with no flag the column is refused outright.
ATTENTION_COLUMNS = {"attention", "attention_line"}
# Person-name parts exist in some public silver tables but are null in every row there
# (silver.PERSON_NAME_FIELDS); a run refuses an input where any is set.
NAME_RULES = (("entity_name", "entity_type_code"), ("licensee_name", "licensee_applicant_type_code"),
              ("entity_name", "applicant_type_code"))
# Where a table carries the withheld flag (withhold.py, PR 84), the flag decides: a name
# shown on a row whose flag is not false is refused, the same check hf-stage makes.
NAME_FLAGS = {"entity_name": "name_withheld", "licensee_name": "licensee_name_withheld"}


class VendorError(SystemExit):
    pass


@dataclass
class View:
    name: str
    sql_path: Path
    description: str


@dataclass
class Manifest:
    folder: Path
    name: str
    title: str
    maintainer: str
    description: str
    stage: str
    licence: str
    documents: list[Path] = field(default_factory=list)
    views: list[View] = field(default_factory=list)


def _inside(folder: Path, rel: str, what: str) -> Path:
    p = (folder / rel).resolve()
    if folder.resolve() not in p.parents or not p.is_file():
        raise VendorError(f"{folder.name}: {what} {rel!r} must be a file inside the vendor folder")
    return p


def load(folder: Path) -> Manifest:
    """Read and check ``vendor.yml``. Every problem is reported at once."""
    folder = Path(folder)
    mf = folder / "vendor.yml"
    if not mf.is_file():
        raise VendorError(f"{folder}: no vendor.yml")
    raw = yaml.safe_load(mf.read_text(encoding="utf-8")) or {}
    problems = []
    if unknown := sorted(set(raw) - MANIFEST_KEYS):
        problems.append(f"unknown keys {unknown}")
    for key in ("name", "title", "maintainer", "stage", "licence"):
        if not isinstance(raw.get(key), str) or not raw.get(key).strip():
            problems.append(f"{key} is required")
    if raw.get("name") != folder.name or not NAME.match(str(raw.get("name", ""))):
        problems.append(f"name must equal the folder name ({folder.name}) and match {NAME.pattern}")
    if raw.get("stage") not in STAGES:
        problems.append(f"stage must be one of {list(STAGES)}")
    docs, views = [], []
    for rel in raw.get("documents") or []:
        try:
            docs.append(_inside(folder, rel, "document"))
        except VendorError as e:
            problems.append(str(e))
    seen = set()
    for v in raw.get("views") or []:
        name = v.get("name", "") if isinstance(v, dict) else ""
        if not VIEW_NAME.match(name) or name in seen:
            problems.append(f"view name {name!r} must be unique and match {VIEW_NAME.pattern}")
            continue
        seen.add(name)
        try:
            views.append(View(name, _inside(folder, v.get("sql", ""), "view sql"), str(v.get("description", ""))))
        except VendorError as e:
            problems.append(str(e))
    if not docs and not views:
        problems.append("give at least one document or one view")
    if problems:
        raise VendorError(f"{mf}:\n  " + "\n  ".join(problems))
    return Manifest(folder, raw["name"], raw["title"], raw["maintainer"], str(raw.get("description", "")),
                    raw["stage"], raw["licence"], docs, views)


def available() -> list[str]:
    return sorted(p.parent.name for p in VENDORS.glob("*/vendor.yml"))


def inputs(data: Path, stage: str) -> dict[str, tuple[str, list[Path]]]:
    """Table name -> (layer, Parquet files) for the public layers a stage may read."""
    data = Path(data)
    out: dict[str, tuple[str, list[Path]]] = {}
    for t in ASR_GOLD:
        out[t] = ("gold", [data / "gold" / f"{t}.parquet"])
    for t in ULS_GOLD:
        out[t] = ("gold", [data / "uls" / "gold" / f"{t}.parquet"])
    if missing := [str(f) for _, files in out.values() for f in files if not f.exists()]:
        raise VendorError("missing gold files, run the builds first:\n  " + "\n  ".join(missing))
    if stage == "silver":
        for root in (data / "silver", data / "uls" / "silver"):
            for entry in sorted(root.iterdir()) if root.exists() else []:
                if entry.is_dir():
                    files = sorted(entry.glob("*/data.parquet"))
                    if files:
                        out[entry.name] = ("silver", files)
                elif entry.suffix == ".parquet":
                    out[entry.stem] = ("silver", [entry])
    return out


def _files_sql(files: list[Path]) -> str:
    listed = ", ".join("'" + str(f).replace("'", "''") + "'" for f in files)
    return f"read_parquet([{listed}], union_by_name = true)"


def privacy_problems(con: duckdb.DuckDBPyConnection, tables: dict[str, tuple[str, list[Path]]]) -> list[str]:
    problems = []
    for name in tables:
        cols = {r[0] for r in con.sql(f"describe {name}").fetchall()}
        flags = sorted(cols & set(NAME_FLAGS.values()))
        if bad := sorted(cols & (CONTACT_COLUMNS | (ATTENTION_COLUMNS if not flags else set()))):
            problems.append(f"{name} has contact columns {bad}")
        for col in sorted(cols & ATTENTION_COLUMNS) if flags else []:
            [(n,)] = con.sql(f"""select count(*) from {name} where {col} is not null
                and {flags[0]} is not false""").fetchall()
            if n:
                problems.append(f"{name}.{col} is set on {n} rows whose name is withheld")
        for col in sorted(cols & set(PERSON_NAME_FIELDS)):
            [(n,)] = con.sql(f"select count({col}) from {name}").fetchall()
            if n:
                problems.append(f"{name}.{col} names {n} people")
        for name_col, flag in NAME_FLAGS.items():
            if {name_col, flag} <= cols:
                [(n,)] = con.sql(f"""select count(*) from {name} where {name_col} is not null
                    and {flag} is not false""").fetchall()
                if n:
                    problems.append(f"{name} shows {n} names on rows whose name is withheld")
        for name_col, type_col in NAME_RULES:
            if {name_col, type_col} <= cols and NAME_FLAGS[name_col] not in cols:
                [(n,)] = con.sql(f"""select count(*) from {name} where {name_col} is not null
                    and (nullif(upper(trim({type_col})), '') is null or upper(trim({type_col})) = 'I')""").fetchall()
                if n:
                    problems.append(f"{name} shows {n} names where the type is Individual or not given")
    return problems


def _sandbox(tables: dict[str, tuple[str, list[Path]]]) -> duckdb.DuckDBPyConnection:
    """A connection that can read exactly these files and nothing else, and cannot be unlocked."""
    con = duckdb.connect()
    files = [str(f) for _, fs in tables.values() for f in fs]
    listed = ", ".join("'" + f.replace("'", "''") + "'" for f in files)
    con.execute(f"set allowed_paths = [{listed}]")
    for name, (_, fs) in tables.items():
        con.execute(f"create view {name} as select * from {_files_sql(fs)}")
    con.execute("set enable_external_access = false")
    con.execute("set autoinstall_known_extensions = false")
    con.execute("set autoload_known_extensions = false")
    con.execute("set lock_configuration = true")
    return con


def _one_select(view: View) -> str:
    sql = view.sql_path.read_text(encoding="utf-8").strip().rstrip(";").strip()
    try:
        statements = duckdb.extract_statements(sql)
    except duckdb.Error as exc:
        raise VendorError(f"view {view.name}: {exc}") from exc
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        raise VendorError(f"view {view.name}: {view.sql_path.name} must hold exactly one select")
    return sql


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _commit() -> str | None:
    try:
        return subprocess.run(["git", "-C", str(EXP), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def run(name: str, data: Path, out: Path, context: Path | None = None, vendors_root: Path = VENDORS) -> dict:
    """Run one vendor's views on the public layers and bundle their documents. Publishes nothing."""
    m = load(Path(vendors_root) / name)
    dest = Path(out) / m.name
    if dest.exists() and any(dest.iterdir()):
        raise VendorError(f"{dest} is not empty")
    tables = inputs(data, m.stage)
    con = _sandbox(tables)
    if problems := privacy_problems(con, tables):
        raise VendorError("not run, the inputs could expose people:\n  " + "\n  ".join(problems))
    sqls = {v.name: _one_select(v) for v in m.views}
    clash = sorted(set(sqls) & set(tables))
    if clash:
        raise VendorError(f"view names {clash} would hide input tables; rename them")

    (dest / "views").mkdir(parents=True)
    results = []
    for v in m.views:
        try:
            rel = con.sql(sqls[v.name])
            columns, types = rel.columns, [str(t) for t in rel.types]
            arrow = rel.to_arrow_table()
        except duckdb.Error as exc:
            raise VendorError(f"view {v.name} failed:\n{exc}") from exc
        if bad := sorted(set(columns) & CONTACT_COLUMNS):
            raise VendorError(f"view {v.name} returns contact columns {bad}")
        target = dest / "views" / f"{v.name}.parquet"
        pq.write_table(arrow, target)
        results.append({"name": v.name, "description": v.description, "file": f"views/{v.name}.parquet",
                        "rows": arrow.num_rows, "columns": dict(zip(columns, types, strict=True)),
                        "sha256": _sha256(target), "sql": sqls[v.name]})

    (dest / "docs").mkdir()
    docs = []
    for d in m.documents:
        rel = d.relative_to(m.folder.resolve())
        target = dest / "docs" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(d, target)
        docs.append({"file": f"docs/{rel.as_posix()}", "sha256": _sha256(target)})
    shutil.copyfile(GUIDELINES, dest / "GUIDELINES.md")
    if context:
        for f in ("llms.txt", "agents/CONTEXT.md", "agents/semantics.json"):
            if (Path(context) / f).is_file():
                (dest / "context" / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(Path(context) / f, dest / "context" / f)

    record = {
        "vendor": {"name": m.name, "title": m.title, "maintainer": m.maintainer, "stage": m.stage,
                   "licence_of_documents": m.licence, "manifest_sha256": _sha256(m.folder / "vendor.yml")},
        "ran_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "engine": f"duckdb {duckdb.__version__}",
        "commit": _commit(),
        "snapshots": {"asr": str(con.sql("select max(snapshot_date) from fact_registration_snapshot").fetchone()[0]),
                      "uls": str(con.sql("select max(snapshot_date) from uls_fact_antenna_snapshot").fetchone()[0])},
        "inputs": {t: {"layer": layer, "rows": con.sql(f"select count(*) from {t}").fetchone()[0]}
                   for t, (layer, _) in tables.items() if any(re.search(rf"\b{t}\b", s) for s in sqls.values())},
        "views": results,
        "documents": docs,
    }
    (dest / "run.json").write_text(json.dumps(record, indent=2, default=str) + "\n", encoding="utf-8")
    return record


def check(names: list[str] | None = None, vendors_root: Path = VENDORS) -> list[str]:
    """Validate manifests and that every view is one select. Does not read data."""
    checked = []
    for name in names or sorted(p.parent.name for p in Path(vendors_root).glob("*/vendor.yml")):
        m = load(Path(vendors_root) / name)
        for v in m.views:
            _one_select(v)
        checked.append(name)
    return checked
